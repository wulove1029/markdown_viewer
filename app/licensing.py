"""Lemon Squeezy License API v1 client with an offline-first local cache.

Activation, validation, and deactivation talk only to HTTPS endpoints.  After a
successful activate or validate the license metadata is written to a
tamper-evident cache: HMAC-bound, then Windows DPAPI-protected through
``secret_store`` (or a local authenticated blob on other platforms).  The raw
license key is never written to QSettings, never logged, and never returned
from public result objects.

Network failures during background revalidation keep a previously valid cache
so an offline Pro user is not locked out.  Only an explicit server-side
revocation, disable, expiry, or missing-instance response clears the cache.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import socket
import ssl
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import secret_store
from .settings_store import APP as SETTINGS_APP
from .version import VERSION

log = logging.getLogger(__name__)

DEFAULT_API_BASE = "https://api.lemonsqueezy.com"
ALLOWED_API_HOSTS = frozenset({"api.lemonsqueezy.com"})
ACTIVATE_PATH = "/v1/licenses/activate"
VALIDATE_PATH = "/v1/licenses/validate"
DEACTIVATE_PATH = "/v1/licenses/deactivate"
REQUEST_TIMEOUT_SECONDS = 15.0
REVALIDATION_INTERVAL_DAYS = 30
CACHE_SCHEMA = 1
CACHE_PREFIX_DPAPI = "mdvlic:dpapi:v1:"
CACHE_PREFIX_LOCAL = "mdvlic:local:v1:"
# Build/runtime product binding.  ``None`` keeps development-mode behavior.
EXPECTED_STORE_ID: int | None = None
EXPECTED_PRODUCT_ID: int | None = None
CLOCK_ROLLBACK_REVALIDATE_SECONDS = 300
CLOCK_ROLLBACK_REJECT_SECONDS = 24 * 3600
MAX_LICENSE_FILE_BYTES = 64 * 1024
_CACHE_FILENAME = "license.cache"
_SECRET_FILENAME = "license.hmac"
_FALLBACK_FILENAME = "license.wrap"
_USER_AGENT = "MarkdownViewer-Licensing"
_MAX_RESPONSE_BYTES = 256 * 1024
_LOCAL_NONCE_LEN = 16
_LOCAL_MAC_LEN = 32
_FALLBACK_KEY_LEN = 32
_UNSET = object()

# Server messages that mean the cached license is no longer valid.
_REVOCATION_MARKERS = (
    "license_key not found",
    "instance_id not found",
    "license key is disabled",
    "license key is expired",
    "subscription is not active",
    "license key is inactive",
)

HttpPost = Callable[[str, Mapping[str, str], float], "HttpResponse"]
ProtectFn = Callable[[bytes], bytes]
UnprotectFn = Callable[[bytes], bytes]


class LicenseError(Exception):
    """Structured licensing failure.  Public APIs convert this into a result."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class LicenseResult:
    """UI-safe outcome of activate / validate / deactivate / cache load."""

    ok: bool
    status: str
    error_code: str | None = None
    error_message: str | None = None
    masked_key: str = ""
    instance_id: str | None = None
    instance_name: str | None = None
    licensed_version: str | None = None
    edition: str | None = None
    validated_at: str | None = None
    expires_at: str | None = None
    product_name: str | None = None
    variant_name: str | None = None
    store_id: int | None = None
    product_id: int | None = None
    variant_id: int | None = None
    from_cache: bool = False
    transient: bool = False

    def __repr__(self) -> str:
        return (
            "LicenseResult("
            f"ok={self.ok!r}, status={self.status!r}, "
            f"error_code={self.error_code!r}, masked_key={self.masked_key!r}, "
            f"instance_id={self.instance_id!r}, from_cache={self.from_cache!r})"
        )


def mask_license_key(license_key: str | None) -> str:
    """Return ``XXXX-…-YYYY`` for a key, or empty when none is present."""
    if not license_key:
        return ""
    cleaned = str(license_key).strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "XXXX-…-YYYY"
    return f"{cleaned[:4]}-…-{cleaned[-4:]}"


def default_instance_name() -> str:
    """A stable, human-readable device label for Lemon Squeezy activations."""
    host = ""
    try:
        host = socket.gethostname().strip()
    except OSError:
        host = ""
    if not host:
        host = os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME") or "device"
    return f"{SETTINGS_APP} ({host})"


def default_cache_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "Markdown Viewer"
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "MarkdownViewer"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _isoformat(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _as_str(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalize_hosts(
    allowed_hosts: frozenset[str] | set[str] | tuple[str, ...] | None,
) -> frozenset[str]:
    if allowed_hosts is None:
        return ALLOWED_API_HOSTS
    return frozenset(host.strip().lower() for host in allowed_hosts if str(host).strip())


def require_https_url(
    url: str,
    *,
    allowed_hosts: frozenset[str] | set[str] | tuple[str, ...] | None = None,
) -> str:
    """Return *url* if it is HTTPS on an allowlisted host; otherwise raise."""
    raw = (url or "").strip()
    parts = urllib.parse.urlsplit(raw)
    if parts.scheme.lower() != "https":
        raise LicenseError("insecure_url", "License API requests require HTTPS")
    if not parts.hostname:
        raise LicenseError("insecure_url", "License API URL is missing a host")
    if parts.username or parts.password:
        raise LicenseError("insecure_url", "License API URL must not include credentials")
    host = parts.hostname.lower()
    if host not in _normalize_hosts(allowed_hosts):
        raise LicenseError("untrusted_host", "License API host is not allowlisted")
    if parts.port not in (None, 443):
        raise LicenseError("untrusted_host", "License API URL must use the default HTTPS port")
    return raw.rstrip("/")


def _redirect_handler(
    allowed_hosts: frozenset[str] | set[str] | tuple[str, ...] | None = None,
) -> urllib.request.HTTPRedirectHandler:
    hosts = _normalize_hosts(allowed_hosts)

    class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
            try:
                require_https_url(newurl, allowed_hosts=hosts)
            except LicenseError as exc:
                raise urllib.error.URLError(exc.message) from exc
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    return _HttpsOnlyRedirectHandler()


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Default redirect guard: HTTPS plus the Lemon Squeezy host allowlist."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        try:
            require_https_url(newurl)
        except LicenseError as exc:
            raise urllib.error.URLError(exc.message) from exc
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def default_http_post(
    url: str,
    fields: Mapping[str, str],
    timeout: float,
    *,
    allowed_hosts: frozenset[str] | set[str] | tuple[str, ...] | None = None,
) -> HttpResponse:
    """POST form fields over verified TLS.  Never disables certificate checks."""
    require_https_url(url, allowed_hosts=allowed_hosts)
    payload = urllib.parse.urlencode(dict(fields)).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": _USER_AGENT,
        },
    )
    context = ssl.create_default_context()
    https_handler = urllib.request.HTTPSHandler(context=context)
    opener = urllib.request.build_opener(https_handler, _redirect_handler(allowed_hosts))
    try:
        with opener.open(request, timeout=timeout) as response:
            body = response.read(_MAX_RESPONSE_BYTES + 1)
            status = int(getattr(response, "status", 200) or 200)
            headers = {str(k): str(v) for k, v in response.headers.items()}
    except urllib.error.HTTPError as exc:
        body = exc.read(_MAX_RESPONSE_BYTES + 1) if exc.fp is not None else b""
        status = int(exc.code)
        headers = {str(k): str(v) for k, v in (exc.headers.items() if exc.headers else [])}
    except TimeoutError as exc:
        raise LicenseError("timeout", "License API request timed out") from exc
    except ssl.SSLError as exc:
        raise LicenseError("tls_error", "License API TLS verification failed") from exc
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, TimeoutError | socket.timeout):
            raise LicenseError("timeout", "License API request timed out") from exc
        if isinstance(reason, ssl.SSLError):
            raise LicenseError("tls_error", "License API TLS verification failed") from exc
        raise LicenseError("network_error", "License API network request failed") from exc
    except OSError as exc:
        raise LicenseError("network_error", "License API network request failed") from exc

    if len(body) > _MAX_RESPONSE_BYTES:
        raise LicenseError("malformed_response", "License API response was too large")
    return HttpResponse(status=status, body=body, headers=headers)


def _canonical_json(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hashlib.sha256(key + nonce + counter.to_bytes(8, "big")).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def _local_protect(data: bytes, key: bytes) -> bytes:
    nonce = os.urandom(_LOCAL_NONCE_LEN)
    stream = _keystream(key, nonce, len(data))
    cipher = bytes(a ^ b for a, b in zip(data, stream, strict=True))
    mac = hmac.new(key, nonce + cipher, hashlib.sha256).digest()
    return nonce + mac + cipher


def _local_unprotect(blob: bytes, key: bytes) -> bytes:
    if len(blob) < _LOCAL_NONCE_LEN + _LOCAL_MAC_LEN:
        raise ValueError("truncated local license blob")
    nonce = blob[:_LOCAL_NONCE_LEN]
    mac = blob[_LOCAL_NONCE_LEN : _LOCAL_NONCE_LEN + _LOCAL_MAC_LEN]
    cipher = blob[_LOCAL_NONCE_LEN + _LOCAL_MAC_LEN :]
    expected = hmac.new(key, nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expected):
        raise ValueError("local license blob failed integrity check")
    stream = _keystream(key, nonce, len(cipher))
    return bytes(a ^ b for a, b in zip(cipher, stream, strict=True))


def _redact_text(text: str, license_key: str | None = None) -> str:
    redacted = text
    if license_key:
        redacted = redacted.replace(license_key, mask_license_key(license_key))
    return redacted


def _sanitize_error_message(message: str | None, license_key: str | None = None) -> str | None:
    if not message:
        return None
    return _redact_text(str(message), license_key)


def _is_revocation_message(message: str | None, license_status: str | None = None) -> bool:
    haystack = " ".join(part for part in (message or "", license_status or "") if part).lower()
    if license_status in {"expired", "disabled", "inactive"}:
        return True
    return any(marker in haystack for marker in _REVOCATION_MARKERS)


def _extract_mapping(value: object) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _atomic_write_bytes(path: Path, data: bytes, *, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(tmp_path, flags, mode)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        os.chmod(tmp_path, mode)
    except OSError:
        pass
    os.replace(tmp_path, path)
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _atomic_write_text(path: Path, text: str, *, mode: int = 0o600) -> None:
    _atomic_write_bytes(path, text.encode("utf-8"), mode=mode)


def _read_capped_bytes(path: Path, *, max_bytes: int = MAX_LICENSE_FILE_BYTES) -> bytes:
    size = path.stat().st_size
    if size > max_bytes:
        raise ValueError("license file exceeds size cap")
    with path.open("rb") as handle:
        data = handle.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("license file exceeds size cap")
    return data


def _read_capped_text(path: Path, *, max_bytes: int = MAX_LICENSE_FILE_BYTES) -> str:
    return _read_capped_bytes(path, max_bytes=max_bytes).decode("utf-8")


class LicenseCache:
    """Encrypted, HMAC-authenticated license cache on disk."""

    def __init__(
        self,
        cache_path: Path | None = None,
        *,
        secret_path: Path | None = None,
        protect: ProtectFn | None = None,
        unprotect: UnprotectFn | None = None,
        use_windows_dpapi: bool | None = None,
        fallback_key_path: Path | None = None,
    ) -> None:
        directory = default_cache_dir()
        self.cache_path = (
            Path(cache_path) if cache_path is not None else directory / _CACHE_FILENAME
        )
        self.secret_path = (
            Path(secret_path)
            if secret_path is not None
            else self.cache_path.with_name(_SECRET_FILENAME)
        )
        self.fallback_key_path = (
            Path(fallback_key_path)
            if fallback_key_path is not None
            else self.cache_path.with_name(_FALLBACK_FILENAME)
        )
        self._protect = protect
        self._unprotect = unprotect
        self._use_windows_dpapi = (
            secret_store._is_windows() if use_windows_dpapi is None else use_windows_dpapi
        )
        self._lock = threading.RLock()

    def save(self, payload: Mapping[str, Any]) -> None:
        record = dict(payload)
        record["schema"] = CACHE_SCHEMA
        mac = self._mac_for(record)
        envelope = {"payload": record, "mac": mac}
        blob = _canonical_json(envelope)
        encoded = self._encode_blob(blob)
        with self._lock:
            _atomic_write_text(self.cache_path, encoded)

    def load(self) -> dict[str, Any] | None:
        with self._lock:
            if not self.cache_path.is_file():
                return None
            try:
                stored = _read_capped_text(self.cache_path).strip()
            except ValueError:
                log.warning("Rejected an oversized license cache")
                return None
            except OSError:
                log.warning("Failed to read the local license cache")
                return None
        try:
            blob = self._decode_blob(stored)
            envelope = json.loads(blob.decode("utf-8"))
        except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
            log.warning("Rejected a corrupted or unreadable license cache")
            return None
        if not isinstance(envelope, dict):
            log.warning("Rejected a license cache with an unexpected envelope")
            return None
        payload = envelope.get("payload")
        mac = envelope.get("mac")
        if not isinstance(payload, dict) or not isinstance(mac, str):
            log.warning("Rejected a license cache missing payload or integrity tag")
            return None
        if payload.get("schema") != CACHE_SCHEMA:
            log.warning("Rejected a license cache with an unsupported schema")
            return None
        expected = self._mac_for(payload)
        if not hmac.compare_digest(mac, expected):
            log.warning("Rejected a tampered license cache")
            return None
        if not payload.get("license_key") or not payload.get("instance_id"):
            log.warning("Rejected a license cache missing required fields")
            return None
        return dict(payload)

    def clear(self) -> None:
        with self._lock:
            tmp_path = self.cache_path.with_name(self.cache_path.name + ".tmp")
            for path in (self.cache_path, tmp_path):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    log.warning("Failed to remove the local license cache")

    def raw_text(self) -> str:
        try:
            return _read_capped_text(self.cache_path)
        except (OSError, ValueError, UnicodeDecodeError):
            return ""

    def _mac_for(self, payload: Mapping[str, Any]) -> str:
        unsigned = {key: value for key, value in payload.items() if key != "mac"}
        digest = hmac.new(self._device_secret(), _canonical_json(unsigned), hashlib.sha256)
        return digest.hexdigest()

    def _device_secret(self) -> bytes:
        with self._lock:
            if self.secret_path.is_file():
                try:
                    stored = _read_capped_text(self.secret_path).strip()
                    return self._decode_blob(stored)
                except (OSError, ValueError, UnicodeDecodeError):
                    log.warning("License cache device secret was unreadable; rotating it")
            secret = os.urandom(32)
            encoded = self._encode_blob(secret)
            _atomic_write_text(self.secret_path, encoded)
            return secret

    def _encode_blob(self, data: bytes) -> str:
        if self._protect is not None:
            protected = self._protect(data)
            return CACHE_PREFIX_DPAPI + base64.b64encode(protected).decode("ascii")
        if self._use_windows_dpapi:
            protected = secret_store._protect_bytes(data)
            return CACHE_PREFIX_DPAPI + base64.b64encode(protected).decode("ascii")
        protected = _local_protect(data, self._fallback_key())
        return CACHE_PREFIX_LOCAL + base64.b64encode(protected).decode("ascii")

    def _decode_blob(self, stored: str) -> bytes:
        if stored.startswith(CACHE_PREFIX_DPAPI):
            raw = base64.b64decode(stored[len(CACHE_PREFIX_DPAPI) :], validate=True)
            if self._unprotect is not None:
                return self._unprotect(raw)
            if not self._use_windows_dpapi and self._protect is None:
                raise ValueError("DPAPI license cache cannot be read on this platform")
            return secret_store._unprotect_bytes(raw)
        if stored.startswith(CACHE_PREFIX_LOCAL):
            raw = base64.b64decode(stored[len(CACHE_PREFIX_LOCAL) :], validate=True)
            return _local_unprotect(raw, self._fallback_key())
        raise ValueError("unrecognized license cache encoding")

    def _fallback_key(self) -> bytes:
        """Return a random local wrap key persisted with 0600 permissions."""
        with self._lock:
            if self.fallback_key_path.is_file():
                data = _read_capped_bytes(self.fallback_key_path)
                if len(data) == _FALLBACK_KEY_LEN:
                    return data
                log.warning("Local license wrap key was invalid; rotating it")
            secret = os.urandom(_FALLBACK_KEY_LEN)
            _atomic_write_bytes(self.fallback_key_path, secret, mode=0o600)
            return secret


class LicenseManager:
    """Activate, validate, and cache a Lemon Squeezy license for this device."""

    def __init__(
        self,
        *,
        api_base: str = DEFAULT_API_BASE,
        cache: LicenseCache | None = None,
        cache_path: Path | None = None,
        http_post: HttpPost | None = None,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
        clock: Callable[[], datetime] | None = None,
        instance_name: str | None = None,
        expected_store_id: int | None | object = _UNSET,
        expected_product_id: int | None | object = _UNSET,
        allowed_hosts: frozenset[str] | set[str] | tuple[str, ...] | None = None,
    ) -> None:
        self.api_base = api_base
        self.cache = cache if cache is not None else LicenseCache(cache_path=cache_path)
        self._http_post = http_post or default_http_post
        self.timeout = timeout
        self._clock = clock or _utc_now
        self._default_instance_name = instance_name
        self.expected_store_id = (
            EXPECTED_STORE_ID if expected_store_id is _UNSET else expected_store_id
        )
        self.expected_product_id = (
            EXPECTED_PRODUCT_ID if expected_product_id is _UNSET else expected_product_id
        )
        self.allowed_hosts = _normalize_hosts(allowed_hosts)
        if self.expected_store_id is None and self.expected_product_id is None:
            log.info(
                "License store/product binding is unset; accepting any Lemon Squeezy "
                "store and product until EXPECTED_STORE_ID / EXPECTED_PRODUCT_ID are set"
            )

    def __repr__(self) -> str:
        snapshot = self.load_cached_license()
        return (
            "LicenseManager("
            f"status={snapshot.status!r}, masked_key={snapshot.masked_key!r})"
        )

    def activate(
        self, license_key: str, instance_name: str | None = None
    ) -> LicenseResult:
        key = (license_key or "").strip()
        if not key:
            return self._error("missing_key", "A license key is required")
        name = (instance_name or self._default_instance_name or default_instance_name()).strip()
        if not name:
            name = default_instance_name()
        response = self._request(ACTIVATE_PATH, {"license_key": key, "instance_name": name}, key)
        if isinstance(response, LicenseResult):
            return response
        status_code, payload = response
        activated = bool(payload.get("activated"))
        error = _as_str(payload.get("error"))
        if status_code >= 400 or not activated:
            code = self._classify_activate_error(status_code, error)
            return LicenseResult(
                ok=False,
                status="inactive",
                error_code=code,
                error_message=_sanitize_error_message(error, key)
                or "License activation failed",
                masked_key=mask_license_key(key),
                transient=status_code >= 500,
            )
        record = self._record_from_api(payload, license_key=key, instance_name=name)
        if record is None:
            return self._error(
                "malformed_response",
                "License activation response was missing required fields",
                masked_key=mask_license_key(key),
            )
        mismatch = self._product_binding_error(record)
        if mismatch is not None:
            return LicenseResult(
                ok=False,
                status="inactive",
                error_code="product_mismatch",
                error_message=mismatch,
                masked_key=mask_license_key(key),
                store_id=_as_int(record.get("store_id")),
                product_id=_as_int(record.get("product_id")),
            )
        try:
            self.cache.save(record)
        except OSError:
            log.warning("Failed to persist the activated license cache")
            return self._error(
                "cache_write_failed",
                "License activated but the local cache could not be saved",
                masked_key=mask_license_key(key),
            )
        log.info("License activated for instance %s (%s)", name, mask_license_key(key))
        return self._result_from_record(record, ok=True, from_cache=False)

    def validate(
        self,
        license_key: str | None = None,
        instance_id: str | None = None,
        *,
        preserve_cache_on_transient: bool = True,
    ) -> LicenseResult:
        cached = self.cache.load()
        key = (license_key or (cached or {}).get("license_key") or "").strip()
        inst = (instance_id or (cached or {}).get("instance_id") or "").strip() or None
        if not key:
            return self._error("missing_key", "No license key is available to validate")
        fields = {"license_key": key}
        if inst:
            fields["instance_id"] = inst
        response = self._request(VALIDATE_PATH, fields, key)
        if isinstance(response, LicenseResult):
            if preserve_cache_on_transient and cached and response.transient:
                return self._result_from_record(
                    cached,
                    ok=True,
                    from_cache=True,
                    error_code=response.error_code,
                    error_message=response.error_message,
                    transient=True,
                )
            return response
        status_code, payload = response
        valid = bool(payload.get("valid"))
        error = _as_str(payload.get("error"))
        license_obj = _extract_mapping(payload.get("license_key"))
        license_status = _as_str(license_obj.get("status"))
        if status_code >= 500:
            result = LicenseResult(
                ok=False,
                status="error",
                error_code="http_error",
                error_message=f"License API returned HTTP {status_code}",
                masked_key=mask_license_key(key),
                transient=True,
            )
            if preserve_cache_on_transient and cached:
                return self._result_from_record(
                    cached,
                    ok=True,
                    from_cache=True,
                    error_code=result.error_code,
                    error_message=result.error_message,
                    transient=True,
                )
            return result
        if status_code >= 400 or not valid:
            revoked = _is_revocation_message(error, license_status) or status_code == 404
            if revoked:
                self.cache.clear()
                return LicenseResult(
                    ok=False,
                    status=license_status or "invalid",
                    error_code="revoked" if license_status != "expired" else "expired",
                    error_message=_sanitize_error_message(error, key)
                    or "License is no longer valid",
                    masked_key=mask_license_key(key),
                )
            return LicenseResult(
                ok=False,
                status="invalid",
                error_code="invalid",
                error_message=_sanitize_error_message(error, key) or "License validation failed",
                masked_key=mask_license_key(key),
                transient=False,
            )
        record = self._record_from_api(
            payload,
            license_key=key,
            instance_name=_as_str((cached or {}).get("instance_name")),
        )
        if record is None:
            if cached:
                return self._result_from_record(
                    cached,
                    ok=True,
                    from_cache=True,
                    error_code="malformed_response",
                    error_message="License validation response was missing required fields",
                    transient=True,
                )
            return self._error(
                "malformed_response",
                "License validation response was missing required fields",
                masked_key=mask_license_key(key),
            )
        mismatch = self._product_binding_error(record)
        if mismatch is not None:
            self.cache.clear()
            return LicenseResult(
                ok=False,
                status="inactive",
                error_code="product_mismatch",
                error_message=mismatch,
                masked_key=mask_license_key(key),
                store_id=_as_int(record.get("store_id")),
                product_id=_as_int(record.get("product_id")),
            )
        try:
            self.cache.save(record)
        except OSError:
            log.warning("Failed to refresh the local license cache after validation")
        log.info("License validated (%s)", mask_license_key(key))
        return self._result_from_record(record, ok=True, from_cache=False)

    def deactivate(
        self, license_key: str | None = None, instance_id: str | None = None
    ) -> LicenseResult:
        cached = self.cache.load()
        key = (license_key or (cached or {}).get("license_key") or "").strip()
        inst = (instance_id or (cached or {}).get("instance_id") or "").strip()
        if not key or not inst:
            if cached is None and not key:
                self.cache.clear()
                return LicenseResult(ok=True, status="inactive", error_code=None)
            return self._error(
                "missing_instance",
                "A stored license key and instance id are required to deactivate",
                masked_key=mask_license_key(key),
            )
        response = self._request(
            DEACTIVATE_PATH, {"license_key": key, "instance_id": inst}, key
        )
        if isinstance(response, LicenseResult):
            return response
        status_code, payload = response
        deactivated = bool(payload.get("deactivated"))
        error = _as_str(payload.get("error"))
        already_gone = status_code == 404 or (
            error is not None and "instance_id not found" in error.lower()
        )
        if status_code >= 500:
            return LicenseResult(
                ok=False,
                status="error",
                error_code="http_error",
                error_message=f"License API returned HTTP {status_code}",
                masked_key=mask_license_key(key),
                instance_id=inst,
                transient=True,
            )
        if not deactivated and not already_gone:
            return LicenseResult(
                ok=False,
                status="active" if cached else "error",
                error_code="deactivate_failed",
                error_message=_sanitize_error_message(error, key)
                or "License deactivation failed",
                masked_key=mask_license_key(key),
                instance_id=inst,
                transient=status_code >= 500,
            )
        self.cache.clear()
        log.info("License deactivated for this device (%s)", mask_license_key(key))
        return LicenseResult(
            ok=True,
            status="inactive",
            masked_key=mask_license_key(key),
            instance_id=inst,
        )

    def load_cached_license(self) -> LicenseResult:
        """Verify the local cache and return a UI-safe snapshot.  No network."""
        record = self.cache.load()
        if record is None:
            if self.cache.cache_path.is_file():
                return LicenseResult(
                    ok=False,
                    status="invalid",
                    error_code="cache_rejected",
                    error_message="Local license cache failed integrity checks",
                    from_cache=True,
                )
            return LicenseResult(ok=False, status="unlicensed", from_cache=True)
        self._touch_last_seen(record)
        inactive = self._inactive_reason(record)
        if inactive is not None:
            return LicenseResult(
                ok=False,
                status=_as_str(record.get("status")) or "invalid",
                error_code=inactive[0],
                error_message=inactive[1],
                masked_key=_as_str(record.get("masked_key")) or "",
                store_id=_as_int(record.get("store_id")),
                product_id=_as_int(record.get("product_id")),
                from_cache=True,
            )
        return self._result_from_record(record, ok=True, from_cache=True)

    def has_valid_pro_license(self) -> bool:
        return self.load_cached_license().ok

    def needs_revalidation(
        self,
        now: datetime | None = None,
        interval_days: int = REVALIDATION_INTERVAL_DAYS,
    ) -> bool:
        record = self.cache.load()
        if record is None:
            return False
        current = self._aware(now or self._clock())
        if self._rollback_seconds(record, current) > CLOCK_ROLLBACK_REVALIDATE_SECONDS:
            return True
        self._touch_last_seen(record, now=current)
        if not self._record_is_active(record, now=current):
            return False
        validated = _parse_datetime(record.get("validated_at"))
        if validated is None:
            return True
        return current - validated >= timedelta(days=max(0, int(interval_days)))

    def revalidate_if_needed(
        self,
        *,
        now: datetime | None = None,
        interval_days: int = REVALIDATION_INTERVAL_DAYS,
        force: bool = False,
        online: bool = True,
    ) -> LicenseResult | None:
        """Silent online revalidation.  Returns None when skipped."""
        if not online:
            return None
        if not force and not self.needs_revalidation(now=now, interval_days=interval_days):
            return None
        return self.validate(preserve_cache_on_transient=True)

    def start_background_revalidation(
        self,
        *,
        now: datetime | None = None,
        interval_days: int = REVALIDATION_INTERVAL_DAYS,
        force: bool = False,
        online: bool = True,
        callback: Callable[[LicenseResult | None], None] | None = None,
    ) -> threading.Thread | None:
        """Run ``revalidate_if_needed`` on a daemon thread.  Never blocks the caller."""
        if not online:
            if callback is not None:
                callback(None)
            return None
        if not force and not self.needs_revalidation(now=now, interval_days=interval_days):
            if callback is not None:
                callback(None)
            return None

        def _worker() -> None:
            result: LicenseResult | None
            try:
                result = self.revalidate_if_needed(
                    now=now,
                    interval_days=interval_days,
                    force=True,
                    online=True,
                )
            except Exception:
                log.warning("Background license revalidation failed unexpectedly")
                result = self.load_cached_license()
            if callback is not None:
                try:
                    callback(result)
                except Exception:
                    log.warning("Background license revalidation callback failed")

        thread = threading.Thread(
            target=_worker, name="license-revalidate", daemon=True
        )
        thread.start()
        return thread

    def _request(
        self, path: str, fields: Mapping[str, str], license_key: str
    ) -> tuple[int, dict[str, Any]] | LicenseResult:
        try:
            base = require_https_url(self.api_base, allowed_hosts=self.allowed_hosts)
            url = f"{base}{path}"
            require_https_url(url, allowed_hosts=self.allowed_hosts)
        except LicenseError as exc:
            return self._error(exc.code, exc.message, masked_key=mask_license_key(license_key))
        try:
            response = self._http_post(url, fields, self.timeout)
        except LicenseError as exc:
            return LicenseResult(
                ok=False,
                status="error",
                error_code=exc.code,
                error_message=_sanitize_error_message(exc.message, license_key),
                masked_key=mask_license_key(license_key),
                transient=exc.code in {"timeout", "tls_error", "network_error"},
            )
        except Exception:
            log.warning("License API transport failed (%s)", mask_license_key(license_key))
            return LicenseResult(
                ok=False,
                status="error",
                error_code="network_error",
                error_message="License API network request failed",
                masked_key=mask_license_key(license_key),
                transient=True,
            )
        try:
            payload = json.loads(response.body.decode("utf-8") or "null")
        except (UnicodeDecodeError, json.JSONDecodeError):
            return LicenseResult(
                ok=False,
                status="error",
                error_code="malformed_response",
                error_message="License API returned malformed JSON",
                masked_key=mask_license_key(license_key),
                transient=True,
            )
        if not isinstance(payload, dict):
            return LicenseResult(
                ok=False,
                status="error",
                error_code="malformed_response",
                error_message="License API returned an unexpected payload",
                masked_key=mask_license_key(license_key),
                transient=True,
            )
        return response.status, payload

    def _record_from_api(
        self,
        payload: Mapping[str, Any],
        *,
        license_key: str,
        instance_name: str | None,
    ) -> dict[str, Any] | None:
        license_obj = _extract_mapping(payload.get("license_key"))
        instance_obj = _extract_mapping(payload.get("instance"))
        meta = _extract_mapping(payload.get("meta"))
        instance_id = _as_str(instance_obj.get("id"))
        if not instance_id:
            cached = self.cache.load()
            instance_id = _as_str((cached or {}).get("instance_id"))
        if not instance_id:
            return None
        status = _as_str(license_obj.get("status")) or "active"
        name = _as_str(instance_obj.get("name")) or instance_name or default_instance_name()
        product_name = _as_str(meta.get("product_name"))
        variant_name = _as_str(meta.get("variant_name"))
        edition = "pro"
        licensed_version = variant_name or product_name or VERSION
        return {
            "schema": CACHE_SCHEMA,
            "status": status,
            "license_key": license_key,
            "masked_key": mask_license_key(license_key),
            "instance_id": instance_id,
            "instance_name": name,
            "validated_at": _isoformat(self._clock()),
            "licensed_version": licensed_version,
            "edition": edition,
            "expires_at": _as_str(license_obj.get("expires_at")),
            "license_key_id": _as_int(license_obj.get("id")),
            "activation_limit": _as_int(license_obj.get("activation_limit")),
            "activation_usage": _as_int(license_obj.get("activation_usage")),
            "store_id": _as_int(meta.get("store_id")),
            "product_id": _as_int(meta.get("product_id")),
            "product_name": product_name,
            "variant_id": _as_int(meta.get("variant_id")),
            "variant_name": variant_name,
            "order_id": _as_int(meta.get("order_id")),
            "last_seen_at": _isoformat(self._clock()),
        }

    def _aware(self, moment: datetime) -> datetime:
        if moment.tzinfo is None:
            return moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc)

    def _product_binding_error(self, record: Mapping[str, Any]) -> str | None:
        store_id = _as_int(record.get("store_id"))
        product_id = _as_int(record.get("product_id"))
        if self.expected_store_id is not None:
            if store_id is None:
                return "License response is missing store_id"
            if store_id != self.expected_store_id:
                return "License store_id does not match this product"
        if self.expected_product_id is not None:
            if product_id is None:
                return "License response is missing product_id"
            if product_id != self.expected_product_id:
                return "License product_id does not match this product"
        return None

    def _last_seen(self, record: Mapping[str, Any]) -> datetime | None:
        return _parse_datetime(record.get("last_seen_at")) or _parse_datetime(
            record.get("validated_at")
        )

    def _rollback_seconds(self, record: Mapping[str, Any], now: datetime) -> float:
        last_seen = self._last_seen(record)
        if last_seen is None:
            return 0.0
        return max(0.0, (last_seen - now).total_seconds())

    def _effective_now(self, record: Mapping[str, Any], now: datetime) -> datetime:
        last_seen = self._last_seen(record)
        if last_seen is None:
            return now
        return max(now, last_seen)

    def _touch_last_seen(
        self, record: dict[str, Any], now: datetime | None = None
    ) -> None:
        current = self._aware(now or self._clock())
        last_seen = self._last_seen(record)
        if last_seen is not None and current <= last_seen:
            return
        record["last_seen_at"] = _isoformat(current)
        try:
            self.cache.save(record)
        except OSError:
            log.warning("Failed to refresh license cache last_seen_at")

    def _inactive_reason(
        self, record: Mapping[str, Any], now: datetime | None = None
    ) -> tuple[str, str] | None:
        current = self._aware(now or self._clock())
        mismatch = self._product_binding_error(record)
        if mismatch is not None:
            return "product_mismatch", mismatch
        rollback = self._rollback_seconds(record, current)
        expires = _parse_datetime(record.get("expires_at"))
        last_seen = self._last_seen(record)
        if expires is not None and last_seen is not None and expires <= last_seen:
            if rollback > CLOCK_ROLLBACK_REVALIDATE_SECONDS or expires <= current:
                return "expired", "Cached license expired relative to last_seen_at"
        if rollback > CLOCK_ROLLBACK_REJECT_SECONDS:
            return (
                "clock_rollback",
                "System clock rolled back beyond the allowed grace period",
            )
        if expires is not None and expires <= self._effective_now(record, current):
            return "expired", "Cached license has expired"
        status = (_as_str(record.get("status")) or "").lower()
        if status != "active" or not record.get("instance_id"):
            return "inactive", "Cached license is not active"
        return None

    def _record_is_active(
        self, record: Mapping[str, Any], now: datetime | None = None
    ) -> bool:
        return self._inactive_reason(record, now=now) is None

    def _result_from_record(
        self,
        record: Mapping[str, Any],
        *,
        ok: bool,
        from_cache: bool,
        error_code: str | None = None,
        error_message: str | None = None,
        transient: bool = False,
    ) -> LicenseResult:
        return LicenseResult(
            ok=ok,
            status=_as_str(record.get("status")) or ("active" if ok else "invalid"),
            error_code=error_code,
            error_message=error_message,
            masked_key=_as_str(record.get("masked_key"))
            or mask_license_key(_as_str(record.get("license_key"))),
            instance_id=_as_str(record.get("instance_id")),
            instance_name=_as_str(record.get("instance_name")),
            licensed_version=_as_str(record.get("licensed_version")),
            edition=_as_str(record.get("edition")),
            validated_at=_as_str(record.get("validated_at")),
            expires_at=_as_str(record.get("expires_at")),
            product_name=_as_str(record.get("product_name")),
            variant_name=_as_str(record.get("variant_name")),
            store_id=_as_int(record.get("store_id")),
            product_id=_as_int(record.get("product_id")),
            variant_id=_as_int(record.get("variant_id")),
            from_cache=from_cache,
            transient=transient,
        )

    def _classify_activate_error(self, status_code: int, error: str | None) -> str:
        text = (error or "").lower()
        if "activation limit" in text:
            return "activation_limit"
        if "not found" in text or status_code == 404:
            return "invalid_key"
        if "expired" in text:
            return "expired"
        if "disabled" in text:
            return "disabled"
        if status_code >= 500:
            return "http_error"
        return "activation_failed"

    def _error(
        self,
        code: str,
        message: str,
        *,
        masked_key: str = "",
    ) -> LicenseResult:
        return LicenseResult(
            ok=False,
            status="error",
            error_code=code,
            error_message=message,
            masked_key=masked_key,
            transient=code in {"timeout", "tls_error", "network_error", "http_error"},
        )


_default_manager: LicenseManager | None = None
_default_lock = threading.Lock()


def get_default_license_manager() -> LicenseManager:
    global _default_manager
    with _default_lock:
        if _default_manager is None:
            _default_manager = LicenseManager()
        return _default_manager
