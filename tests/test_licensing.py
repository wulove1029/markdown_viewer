"""Offline-safe tests for Lemon Squeezy licensing and the Free/Pro feature gate."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import stat
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import feature_gate, licensing
from app.feature_gate import (
    ENFORCE_PRO_GATING,
    FEATURE_MANIFEST,
    FeatureId,
    FeatureTier,
    get_feature_tier,
    get_license_summary,
    is_feature_unlocked,
    list_free_features,
    list_pro_features,
)
from app.licensing import (
    ACTIVATE_PATH,
    DEACTIVATE_PATH,
    VALIDATE_PATH,
    HttpResponse,
    LicenseCache,
    LicenseError,
    LicenseManager,
    _HttpsOnlyRedirectHandler,
    default_http_post,
    mask_license_key,
    require_https_url,
)

RAW_KEY = "38b1460a-5104-4067-a91d-77b872934d51"
INSTANCE_ID = "47596ad9-a811-4ebf-ac8a-03fc7b6d2a17"
INSTANCE_NAME = "MarkdownViewer (test-device)"
FIXED_NOW = datetime(2026, 12, 22, 4, 0, tzinfo=timezone.utc)
_FAKE_PREFIX = b"fake-dpapi:"


def _protect(data: bytes) -> bytes:
    return _FAKE_PREFIX + data[::-1]


def _unprotect(data: bytes) -> bytes:
    if not data.startswith(_FAKE_PREFIX):
        raise OSError("stub decrypt failed")
    return data[len(_FAKE_PREFIX) :][::-1]


def _activate_payload(*, activated: bool = True, error: str | None = None) -> dict:
    payload = {
        "activated": activated,
        "error": error,
        "license_key": {
            "id": 1,
            "status": "active" if activated else "inactive",
            "key": RAW_KEY,
            "activation_limit": 5,
            "activation_usage": 1 if activated else 5,
            "created_at": "2021-01-24T14:15:07.000000Z",
            "expires_at": None,
        },
        "meta": {
            "store_id": 1,
            "order_id": 2,
            "order_item_id": 3,
            "product_id": 4,
            "product_name": "Markdown Viewer Pro",
            "variant_id": 5,
            "variant_name": "Perpetual",
            "customer_id": 6,
            "customer_name": "Jane Doe",
            "customer_email": "jane@example.com",
        },
    }
    if activated:
        payload["instance"] = {
            "id": INSTANCE_ID,
            "name": INSTANCE_NAME,
            "created_at": "2021-04-06T14:15:07.000000Z",
        }
    return payload


def _validate_payload(
    *, valid: bool = True, error: str | None = None, status: str = "active"
) -> dict:
    return {
        "valid": valid,
        "error": error,
        "license_key": {
            "id": 1,
            "status": status,
            "key": RAW_KEY,
            "activation_limit": 5,
            "activation_usage": 1,
            "created_at": "2021-01-24T14:15:07.000000Z",
            "expires_at": None,
        },
        "instance": {
            "id": INSTANCE_ID,
            "name": INSTANCE_NAME,
            "created_at": "2021-02-24T14:15:07.000000Z",
        },
        "meta": {
            "store_id": 1,
            "order_id": 2,
            "product_id": 4,
            "product_name": "Markdown Viewer Pro",
            "variant_id": 5,
            "variant_name": "Perpetual",
        },
    }


def _deactivate_payload(*, deactivated: bool = True, error: str | None = None) -> dict:
    return {
        "deactivated": deactivated,
        "error": error,
        "license_key": {
            "id": 1,
            "status": "inactive",
            "key": RAW_KEY,
            "activation_limit": 5,
            "activation_usage": 0,
            "created_at": "2021-01-24T14:15:07.000000Z",
            "expires_at": None,
        },
        "meta": {"store_id": 1, "product_id": 4, "variant_id": 5},
    }


class FakeTransport:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str], float]] = []
        self.responses: dict[str, HttpResponse | Exception] = {}

    def set_json(self, path: str, payload: dict, status: int = 200) -> None:
        self.responses[path] = HttpResponse(
            status=status, body=json.dumps(payload).encode("utf-8")
        )

    def set_raw(self, path: str, body: bytes, status: int = 200) -> None:
        self.responses[path] = HttpResponse(status=status, body=body)

    def set_error(self, path: str, error: Exception) -> None:
        self.responses[path] = error

    def __call__(self, url: str, fields: dict[str, str] | object, timeout: float) -> HttpResponse:
        mapped = dict(fields)  # type: ignore[arg-type]
        self.calls.append((url, mapped, timeout))
        for suffix, response in self.responses.items():
            if url.endswith(suffix):
                if isinstance(response, Exception):
                    raise response
                return response
        raise AssertionError(f"unexpected license URL: {url}")


@pytest.fixture
def cache(tmp_path: Path) -> LicenseCache:
    return LicenseCache(
        cache_path=tmp_path / "license.cache",
        secret_path=tmp_path / "license.hmac",
        protect=_protect,
        unprotect=_unprotect,
        use_windows_dpapi=True,
    )


@pytest.fixture
def transport() -> FakeTransport:
    return FakeTransport()


@pytest.fixture
def manager(cache: LicenseCache, transport: FakeTransport) -> LicenseManager:
    return LicenseManager(
        cache=cache,
        http_post=transport,
        clock=lambda: FIXED_NOW,
        instance_name=INSTANCE_NAME,
    )


def _activate_ok(manager: LicenseManager, transport: FakeTransport) -> None:
    transport.set_json(ACTIVATE_PATH, _activate_payload())
    result = manager.activate(RAW_KEY, instance_name=INSTANCE_NAME)
    assert result.ok is True
    assert result.masked_key == mask_license_key(RAW_KEY)


def test_mask_license_key_hides_the_middle():
    assert mask_license_key(RAW_KEY) == "38b1-…-4d51"
    assert RAW_KEY not in mask_license_key(RAW_KEY)
    assert mask_license_key("short") == "XXXX-…-YYYY"
    assert mask_license_key("") == ""


def test_activate_success_persists_masked_metadata_only(
    manager: LicenseManager, transport: FakeTransport, cache: LicenseCache, caplog
):
    transport.set_json(ACTIVATE_PATH, _activate_payload())
    with caplog.at_level(logging.INFO, logger="app.licensing"):
        result = manager.activate(RAW_KEY, instance_name=INSTANCE_NAME)

    assert result.ok is True
    assert result.status == "active"
    assert result.instance_id == INSTANCE_ID
    assert result.instance_name == INSTANCE_NAME
    assert result.edition == "pro"
    assert result.product_name == "Markdown Viewer Pro"
    assert result.masked_key == "38b1-…-4d51"
    assert RAW_KEY not in repr(result)
    assert RAW_KEY not in repr(manager)

    stored = cache.raw_text()
    secret = cache.secret_path.read_text(encoding="utf-8")
    assert RAW_KEY not in stored
    assert RAW_KEY not in secret
    assert stored.startswith(licensing.CACHE_PREFIX_DPAPI)
    loaded = cache.load()
    assert loaded is not None
    assert loaded["license_key"] == RAW_KEY
    assert loaded["masked_key"] == "38b1-…-4d51"

    joined = " ".join(record.getMessage() for record in caplog.records)
    assert RAW_KEY not in joined
    assert "38b1-…-4d51" in joined
    assert transport.calls[0][0].startswith("https://")
    assert transport.calls[0][1]["license_key"] == RAW_KEY


def test_activate_invalid_key_does_not_write_cache(
    manager: LicenseManager, transport: FakeTransport, cache: LicenseCache
):
    transport.set_json(
        ACTIVATE_PATH,
        {"activated": False, "error": "license_key not found."},
        status=404,
    )
    result = manager.activate("not-a-real-key")
    assert result.ok is False
    assert result.error_code == "invalid_key"
    assert cache.load() is None
    assert not cache.cache_path.exists()


def test_activate_limit_reached(
    manager: LicenseManager, transport: FakeTransport, cache: LicenseCache
):
    transport.set_json(
        ACTIVATE_PATH,
        _activate_payload(
            activated=False, error="This license key has reached the activation limit."
        ),
        status=400,
    )
    result = manager.activate(RAW_KEY)
    assert result.ok is False
    assert result.error_code == "activation_limit"
    assert RAW_KEY not in (result.error_message or "")
    assert cache.load() is None


def test_offline_cache_allows_pro_without_network(
    manager: LicenseManager, transport: FakeTransport
):
    _activate_ok(manager, transport)
    transport.calls.clear()
    snapshot = manager.load_cached_license()
    assert snapshot.ok is True
    assert snapshot.from_cache is True
    assert snapshot.masked_key == "38b1-…-4d51"
    assert manager.has_valid_pro_license() is True
    assert transport.calls == []


def test_tampered_cache_is_rejected(
    manager: LicenseManager, transport: FakeTransport, cache: LicenseCache
):
    _activate_ok(manager, transport)
    original = cache.cache_path.read_text(encoding="utf-8")
    cache.cache_path.write_text(original[:-4] + "abcd", encoding="utf-8")
    snapshot = manager.load_cached_license()
    assert snapshot.ok is False
    assert snapshot.error_code == "cache_rejected"
    assert manager.has_valid_pro_license() is False


def test_corrupted_cache_payload_is_rejected(
    manager: LicenseManager, transport: FakeTransport, cache: LicenseCache
):
    _activate_ok(manager, transport)
    cache.cache_path.write_text("mdvlic:dpapi:v1:not-valid-base64!!", encoding="utf-8")
    snapshot = manager.load_cached_license()
    assert snapshot.ok is False
    assert snapshot.error_code == "cache_rejected"


def test_hmac_mismatch_rejects_rewritten_plaintext_fields(
    manager: LicenseManager, transport: FakeTransport, cache: LicenseCache
):
    _activate_ok(manager, transport)
    record = cache.load()
    assert record is not None
    record["status"] = "active"
    record["edition"] = "pro"
    # Re-encode a payload whose MAC no longer matches the mutated fields.
    envelope = {"payload": record, "mac": "00" * 32}
    blob = json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8")
    cache.cache_path.write_text(
        licensing.CACHE_PREFIX_DPAPI + base64.b64encode(_protect(blob)).decode("ascii"),
        encoding="utf-8",
    )
    assert cache.load() is None
    assert manager.has_valid_pro_license() is False


def test_deactivate_clears_cache_for_device_transfer(
    manager: LicenseManager, transport: FakeTransport, cache: LicenseCache
):
    _activate_ok(manager, transport)
    transport.set_json(DEACTIVATE_PATH, _deactivate_payload())
    result = manager.deactivate()
    assert result.ok is True
    assert result.status == "inactive"
    assert cache.load() is None
    assert not cache.cache_path.exists()
    assert manager.has_valid_pro_license() is False
    assert transport.calls[-1][1]["instance_id"] == INSTANCE_ID


def test_deactivate_transient_error_preserves_cache(
    manager: LicenseManager, transport: FakeTransport
):
    _activate_ok(manager, transport)
    transport.set_error(DEACTIVATE_PATH, LicenseError("timeout", "License API request timed out"))
    result = manager.deactivate()
    assert result.ok is False
    assert result.transient is True
    assert manager.has_valid_pro_license() is True


def test_needs_revalidation_interval(manager: LicenseManager, transport: FakeTransport):
    _activate_ok(manager, transport)
    skipped = manager.revalidate_if_needed(now=FIXED_NOW + timedelta(days=10), online=True)
    assert skipped is None
    assert manager.needs_revalidation(now=FIXED_NOW + timedelta(days=29)) is False
    assert manager.needs_revalidation(now=FIXED_NOW + timedelta(days=30)) is True
    offline = manager.revalidate_if_needed(now=FIXED_NOW + timedelta(days=40), online=False)
    assert offline is None


def test_background_revalidation_skips_within_interval(
    manager: LicenseManager, transport: FakeTransport
):
    _activate_ok(manager, transport)
    transport.calls.clear()
    thread = manager.start_background_revalidation(
        now=FIXED_NOW + timedelta(days=5), online=True
    )
    assert thread is None
    assert transport.calls == []


def test_background_revalidation_runs_after_interval(
    manager: LicenseManager, transport: FakeTransport
):
    _activate_ok(manager, transport)
    transport.set_json(VALIDATE_PATH, _validate_payload())
    done = threading.Event()
    seen: list[object] = []

    def _callback(result):
        seen.append(result)
        done.set()

    thread = manager.start_background_revalidation(
        now=FIXED_NOW + timedelta(days=31),
        online=True,
        callback=_callback,
    )
    assert thread is not None
    assert done.wait(2.0)
    thread.join(2.0)
    assert seen and seen[0] is not None
    assert seen[0].ok is True  # type: ignore[union-attr]
    assert any(url.endswith(VALIDATE_PATH) for url, _fields, _timeout in transport.calls)


def test_transient_validate_error_preserves_offline_cache(
    manager: LicenseManager, transport: FakeTransport
):
    _activate_ok(manager, transport)
    transport.set_error(VALIDATE_PATH, LicenseError("timeout", "License API request timed out"))
    result = manager.validate()
    assert result.ok is True
    assert result.from_cache is True
    assert result.transient is True
    assert manager.has_valid_pro_license() is True

    transport.set_json(VALIDATE_PATH, {"error": "upstream"}, status=503)
    result = manager.validate()
    assert result.ok is True
    assert result.from_cache is True
    assert manager.load_cached_license().ok is True


def test_explicit_revocation_clears_cache(
    manager: LicenseManager, transport: FakeTransport, cache: LicenseCache
):
    _activate_ok(manager, transport)
    transport.set_json(
        VALIDATE_PATH,
        _validate_payload(valid=False, error="This license key is disabled.", status="disabled"),
        status=400,
    )
    result = manager.validate()
    assert result.ok is False
    assert result.error_code == "revoked"
    assert cache.load() is None
    assert manager.has_valid_pro_license() is False


def test_expired_license_clears_cache(
    manager: LicenseManager, transport: FakeTransport
):
    _activate_ok(manager, transport)
    transport.set_json(
        VALIDATE_PATH,
        _validate_payload(valid=False, error="This license key is expired.", status="expired"),
        status=400,
    )
    result = manager.validate()
    assert result.ok is False
    assert result.error_code == "expired"
    assert manager.has_valid_pro_license() is False


def test_malformed_json_is_structured_and_preserves_cache(
    manager: LicenseManager, transport: FakeTransport
):
    _activate_ok(manager, transport)
    transport.set_raw(VALIDATE_PATH, b"{not-json", status=200)
    result = manager.validate()
    assert result.ok is True
    assert result.from_cache is True
    assert result.error_code == "malformed_response"
    assert manager.has_valid_pro_license() is True


def test_http_base_url_is_rejected(cache: LicenseCache, transport: FakeTransport):
    manager = LicenseManager(
        api_base="http://api.lemonsqueezy.com",
        cache=cache,
        http_post=transport,
        clock=lambda: FIXED_NOW,
    )
    result = manager.activate(RAW_KEY)
    assert result.ok is False
    assert result.error_code == "insecure_url"
    assert transport.calls == []
    with pytest.raises(LicenseError) as exc:
        require_https_url("http://api.lemonsqueezy.com/v1/licenses/activate")
    assert exc.value.code == "insecure_url"


def test_default_http_post_rejects_http_without_opening_a_socket():
    with pytest.raises(LicenseError) as exc:
        default_http_post(
            "http://api.lemonsqueezy.com/v1/licenses/activate",
            {"license_key": RAW_KEY, "instance_name": INSTANCE_NAME},
            1.0,
        )
    assert exc.value.code == "insecure_url"


def test_validate_uses_stored_key_and_instance(
    manager: LicenseManager, transport: FakeTransport
):
    _activate_ok(manager, transport)
    transport.set_json(VALIDATE_PATH, _validate_payload())
    result = manager.validate()
    assert result.ok is True
    assert result.from_cache is False
    _url, fields, _timeout = transport.calls[-1]
    assert fields["license_key"] == RAW_KEY
    assert fields["instance_id"] == INSTANCE_ID


def test_feature_manifest_covers_28_free_and_pro_features():
    assert len(FEATURE_MANIFEST) == 28
    assert len(list_free_features()) == 7
    assert len(list_pro_features()) == 21
    assert set(list_free_features()).isdisjoint(set(list_pro_features()))
    assert get_feature_tier(FeatureId.MARKDOWN_READING) is FeatureTier.FREE
    assert get_feature_tier(FeatureId.SMART_JUMP) is FeatureTier.PRO
    assert get_feature_tier(FeatureId.OFFICE_PREVIEW) is FeatureTier.PRO


def test_gating_disabled_unlocks_every_feature(manager: LicenseManager):
    assert ENFORCE_PRO_GATING is False
    assert feature_gate.ENFORCE_PRO_GATING is False
    for feature_id in FEATURE_MANIFEST:
        assert is_feature_unlocked(feature_id, license_manager=manager) is True
        assert is_feature_unlocked(feature_id, enforce=False, license_manager=manager) is True


def test_gating_enabled_locks_pro_without_license(manager: LicenseManager):
    for feature_id in list_free_features():
        assert is_feature_unlocked(feature_id, enforce=True, license_manager=manager) is True
    for feature_id in list_pro_features():
        assert is_feature_unlocked(feature_id, enforce=True, license_manager=manager) is False
    assert is_feature_unlocked("not_a_feature", enforce=True, license_manager=manager) is False


def test_gating_enabled_unlocks_pro_with_valid_license(
    manager: LicenseManager, transport: FakeTransport
):
    _activate_ok(manager, transport)
    for feature_id in FEATURE_MANIFEST:
        assert is_feature_unlocked(feature_id, enforce=True, license_manager=manager) is True


def test_tampered_cache_does_not_unlock_pro_when_gating(
    manager: LicenseManager, transport: FakeTransport, cache: LicenseCache
):
    _activate_ok(manager, transport)
    cache.cache_path.write_text("tampered", encoding="utf-8")
    assert (
        is_feature_unlocked(FeatureId.MINIMAP, enforce=True, license_manager=manager) is False
    )
    assert (
        is_feature_unlocked(FeatureId.BASIC_EXPORT, enforce=True, license_manager=manager)
        is True
    )


def test_license_summary_never_exposes_raw_key(
    manager: LicenseManager, transport: FakeTransport
):
    empty = get_license_summary(manager)
    assert empty["tier"] == "free"
    assert empty["status"] == "unlicensed"
    assert empty["masked_key"] == ""
    assert empty["gating_enforced"] is False
    assert RAW_KEY not in json.dumps(empty)
    assert "license_key" not in empty

    _activate_ok(manager, transport)
    summary = get_license_summary(manager, enforce=True)
    dumped = json.dumps(summary)
    assert summary["tier"] == "pro"
    assert summary["status"] == "active"
    assert summary["masked_key"] == "38b1-…-4d51"
    assert summary["instance_name"] == INSTANCE_NAME
    assert summary["validated_at"]
    assert summary["gating_enforced"] is True
    assert RAW_KEY not in dumped
    assert "license_key" not in summary
    assert "jane@example.com" not in dumped


def test_activate_network_failure_is_structured(
    manager: LicenseManager, transport: FakeTransport
):
    transport.set_error(
        ACTIVATE_PATH, LicenseError("network_error", "License API network request failed")
    )
    result = manager.activate(RAW_KEY)
    assert result.ok is False
    assert result.error_code == "network_error"
    assert result.transient is True
    assert RAW_KEY not in repr(result)


def test_qsettings_are_not_used_for_the_raw_key(
    manager: LicenseManager, transport: FakeTransport, tmp_path: Path
):
    from PySide6.QtCore import QSettings

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    _activate_ok(manager, transport)
    settings.sync()
    ini_path = tmp_path / "settings.ini"
    text = ini_path.read_text(encoding="utf-8") if ini_path.exists() else ""
    assert RAW_KEY not in text


def _bound_manager(
    cache: LicenseCache,
    transport: FakeTransport,
    *,
    store_id: int | None = 1,
    product_id: int | None = 4,
    clock=None,
) -> LicenseManager:
    return LicenseManager(
        cache=cache,
        http_post=transport,
        clock=clock or (lambda: FIXED_NOW),
        instance_name=INSTANCE_NAME,
        expected_store_id=store_id,
        expected_product_id=product_id,
    )


def test_activate_rejects_store_or_product_mismatch(
    cache: LicenseCache, transport: FakeTransport
):
    manager = _bound_manager(cache, transport, store_id=99, product_id=4)
    transport.set_json(ACTIVATE_PATH, _activate_payload())
    result = manager.activate(RAW_KEY, instance_name=INSTANCE_NAME)
    assert result.ok is False
    assert result.error_code == "product_mismatch"
    assert cache.load() is None

    manager = _bound_manager(cache, transport, store_id=1, product_id=77)
    result = manager.activate(RAW_KEY, instance_name=INSTANCE_NAME)
    assert result.ok is False
    assert result.error_code == "product_mismatch"
    assert cache.load() is None


def test_activate_rejects_missing_store_or_product_id(
    cache: LicenseCache, transport: FakeTransport
):
    manager = _bound_manager(cache, transport)
    payload = _activate_payload()
    payload["meta"].pop("store_id")
    transport.set_json(ACTIVATE_PATH, payload)
    result = manager.activate(RAW_KEY)
    assert result.ok is False
    assert result.error_code == "product_mismatch"
    assert cache.load() is None


def test_validate_rejects_product_mismatch_and_clears_cache(
    cache: LicenseCache, transport: FakeTransport
):
    unbound = LicenseManager(
        cache=cache,
        http_post=transport,
        clock=lambda: FIXED_NOW,
        instance_name=INSTANCE_NAME,
    )
    _activate_ok(unbound, transport)
    manager = _bound_manager(cache, transport, store_id=1, product_id=4)
    payload = _validate_payload()
    payload["meta"]["product_id"] = 123
    transport.set_json(VALIDATE_PATH, payload)
    result = manager.validate()
    assert result.ok is False
    assert result.error_code == "product_mismatch"
    assert cache.load() is None


def test_cached_record_with_wrong_product_is_inactive(
    cache: LicenseCache, transport: FakeTransport
):
    unbound = LicenseManager(
        cache=cache,
        http_post=transport,
        clock=lambda: FIXED_NOW,
        instance_name=INSTANCE_NAME,
    )
    _activate_ok(unbound, transport)
    bound = _bound_manager(cache, transport, store_id=8, product_id=4)
    snapshot = bound.load_cached_license()
    assert snapshot.ok is False
    assert snapshot.error_code == "product_mismatch"
    assert bound.has_valid_pro_license() is False
    assert bound._record_is_active(cache.load() or {}) is False


def test_matching_store_and_product_ids_are_accepted(
    cache: LicenseCache, transport: FakeTransport
):
    manager = _bound_manager(cache, transport)
    _activate_ok(manager, transport)
    assert manager.has_valid_pro_license() is True
    transport.set_json(VALIDATE_PATH, _validate_payload())
    result = manager.validate()
    assert result.ok is True
    assert result.store_id == 1
    assert result.product_id == 4


def test_clock_rollback_over_five_minutes_requires_revalidation(
    cache: LicenseCache, transport: FakeTransport
):
    current = {"now": FIXED_NOW}
    manager = LicenseManager(
        cache=cache,
        http_post=transport,
        clock=lambda: current["now"],
        instance_name=INSTANCE_NAME,
    )
    _activate_ok(manager, transport)
    current["now"] = FIXED_NOW + timedelta(minutes=10)
    assert manager.load_cached_license().ok is True
    current["now"] = FIXED_NOW + timedelta(minutes=4)
    assert manager.needs_revalidation() is True
    assert manager.has_valid_pro_license() is True


def test_severe_clock_rollback_rejects_active_status(
    cache: LicenseCache, transport: FakeTransport
):
    current = {"now": FIXED_NOW}
    manager = LicenseManager(
        cache=cache,
        http_post=transport,
        clock=lambda: current["now"],
        instance_name=INSTANCE_NAME,
    )
    _activate_ok(manager, transport)
    current["now"] = FIXED_NOW + timedelta(hours=2)
    assert manager.load_cached_license().ok is True
    current["now"] = FIXED_NOW - timedelta(hours=23)
    snapshot = manager.load_cached_license()
    assert snapshot.ok is False
    assert snapshot.error_code == "clock_rollback"
    assert manager.needs_revalidation() is True
    assert manager.has_valid_pro_license() is False


def test_clock_rollback_rejects_license_expired_relative_to_last_seen(
    cache: LicenseCache, transport: FakeTransport
):
    current = {"now": FIXED_NOW}
    manager = LicenseManager(
        cache=cache,
        http_post=transport,
        clock=lambda: current["now"],
        instance_name=INSTANCE_NAME,
    )
    payload = _activate_payload()
    payload["license_key"]["expires_at"] = (FIXED_NOW + timedelta(hours=1)).isoformat()
    transport.set_json(ACTIVATE_PATH, payload)
    assert manager.activate(RAW_KEY, instance_name=INSTANCE_NAME).ok is True
    current["now"] = FIXED_NOW + timedelta(hours=2)
    expired = manager.load_cached_license()
    assert expired.ok is False
    current["now"] = FIXED_NOW + timedelta(minutes=30)
    snapshot = manager.load_cached_license()
    assert snapshot.ok is False
    assert snapshot.error_code == "expired"
    assert manager.has_valid_pro_license() is False


def test_non_windows_fallback_secret_is_random_and_private(tmp_path: Path):
    cache_a = LicenseCache(
        cache_path=tmp_path / "a" / "license.cache",
        secret_path=tmp_path / "a" / "license.hmac",
        fallback_key_path=tmp_path / "a" / "license.wrap",
        use_windows_dpapi=False,
    )
    cache_b = LicenseCache(
        cache_path=tmp_path / "b" / "license.cache",
        secret_path=tmp_path / "b" / "license.hmac",
        fallback_key_path=tmp_path / "b" / "license.wrap",
        use_windows_dpapi=False,
    )
    key_a = cache_a._fallback_key()
    key_b = cache_b._fallback_key()
    assert len(key_a) == 32
    assert key_a != key_b
    predictable = hashlib.sha256(
        f"{cache_a.cache_path.resolve()}|{sys.platform}|markdown-viewer-license".encode()
    ).digest()
    assert key_a != predictable
    assert cache_a._fallback_key() == key_a
    if sys.platform != "win32":
        mode = stat.S_IMODE(cache_a.fallback_key_path.stat().st_mode)
        assert mode == 0o600
    stored = cache_a.fallback_key_path.read_bytes()
    assert stored == key_a

    transport = FakeTransport()
    manager = LicenseManager(
        cache=cache_a,
        http_post=transport,
        clock=lambda: FIXED_NOW,
        instance_name=INSTANCE_NAME,
    )
    _activate_ok(manager, transport)
    assert cache_a.raw_text().startswith(licensing.CACHE_PREFIX_LOCAL)
    assert RAW_KEY not in cache_a.raw_text()
    assert manager.has_valid_pro_license() is True


def test_api_base_host_allowlist_rejects_foreign_https_hosts(
    cache: LicenseCache, transport: FakeTransport
):
    manager = LicenseManager(
        api_base="https://evil.example",
        cache=cache,
        http_post=transport,
        clock=lambda: FIXED_NOW,
    )
    result = manager.activate(RAW_KEY)
    assert result.ok is False
    assert result.error_code == "untrusted_host"
    assert transport.calls == []
    with pytest.raises(LicenseError) as exc:
        require_https_url("https://evil.example/v1/licenses/activate")
    assert exc.value.code == "untrusted_host"


def test_test_allowlist_parameter_permits_explicit_host(
    cache: LicenseCache, transport: FakeTransport
):
    manager = LicenseManager(
        api_base="https://licenses.test.local",
        cache=cache,
        http_post=transport,
        clock=lambda: FIXED_NOW,
        allowed_hosts=("licenses.test.local",),
        instance_name=INSTANCE_NAME,
    )
    transport.set_json(ACTIVATE_PATH, _activate_payload())
    result = manager.activate(RAW_KEY, instance_name=INSTANCE_NAME)
    assert result.ok is True
    assert transport.calls[0][0].startswith("https://licenses.test.local/")


def test_redirect_handler_rejects_non_allowlisted_hosts():
    handler = _HttpsOnlyRedirectHandler()
    with pytest.raises(Exception) as exc:
        handler.redirect_request(
            None, None, 302, "Found", {}, "https://evil.example/v1/licenses/activate"
        )
    assert "allowlisted" in str(exc.value).lower() or "https" in str(exc.value).lower()
    with pytest.raises(Exception):
        handler.redirect_request(
            None, None, 302, "Found", {}, "http://api.lemonsqueezy.com/v1/licenses/activate"
        )


def test_oversized_cache_and_secret_files_are_rejected(
    manager: LicenseManager, transport: FakeTransport, cache: LicenseCache
):
    _activate_ok(manager, transport)
    cache.cache_path.write_bytes(b"x" * (licensing.MAX_LICENSE_FILE_BYTES + 1))
    snapshot = manager.load_cached_license()
    assert snapshot.ok is False
    assert snapshot.error_code == "cache_rejected"

    cache.cache_path.write_text("placeholder", encoding="utf-8")
    cache.secret_path.write_bytes(b"y" * (licensing.MAX_LICENSE_FILE_BYTES + 1))
    assert cache.load() is None


def test_license_hmac_is_written_atomically(
    manager: LicenseManager, transport: FakeTransport, cache: LicenseCache
):
    _activate_ok(manager, transport)
    assert cache.secret_path.is_file()
    assert not cache.secret_path.with_name(cache.secret_path.name + ".tmp").exists()
    if sys.platform != "win32":
        mode = stat.S_IMODE(cache.secret_path.stat().st_mode)
        assert mode == 0o600
        cache_mode = stat.S_IMODE(cache.cache_path.stat().st_mode)
        assert cache_mode == 0o600
    assert os.path.getsize(cache.secret_path) <= licensing.MAX_LICENSE_FILE_BYTES
