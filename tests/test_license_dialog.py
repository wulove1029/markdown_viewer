"""Pro license dialog fallback, mock backend flows, and key handling."""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QElapsedTimer, Qt, QThreadPool
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QProgressBar, QPushButton
from shiboken6 import delete, isValid

from app.i18n import set_language
from app.license_dialog import (
    LicenseDialog,
    LicensingAdapter,
    import_licensing_backend,
    normalize_license_key,
    show_license_dialog,
)
from app.licensing import (
    ACTIVATE_PATH,
    DEACTIVATE_PATH,
    VALIDATE_PATH,
    HttpResponse,
    LicenseCache,
    LicenseError,
    LicenseManager,
)
from app.theme import DARK, LIGHT


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def _zh_tw():
    set_language("zh-TW")
    yield
    set_language("zh-TW")


@pytest.fixture(autouse=True)
def _no_leaked_workers(qapp):
    yield
    assert QThreadPool.globalInstance().waitForDone(15000), "License worker did not stop"
    qapp.processEvents()


def _wait(qapp, predicate, timeout_ms=5000):
    timer = QElapsedTimer()
    timer.start()
    while not predicate() and timer.elapsed() < timeout_ms:
        qapp.processEvents()
        QTest.qWait(5)
    return predicate()


def _run(qapp, dialog, action) -> str:
    """Start *action*, wait until its outcome is shown, and return the feedback state."""
    assert action() is None  # handed to the worker pool, not refused
    assert _wait(qapp, dialog.findChild(QPushButton, "licenseActivateButton").isEnabled)
    return dialog.findChild(QLabel, "licenseFeedback").property("state")


class _MockBackend:
    def __init__(self):
        self.key = ""
        self.active = False
        self.calls: list[str] = []

    def status(self):
        if not self.active:
            return {"status": "未啟用", "tier": "Free", "device": "desk-1", "expires": ""}
        return {
            "status": "已啟用",
            "tier": "Pro",
            "device": "desk-1",
            "expires": "2027-12-31",
        }

    def activate(self, key: str):
        self.calls.append("activate")
        self.key = key
        if key == "BAD-KEY":
            return {"ok": False, "message": "授權金鑰無效或無法啟用。"}
        self.active = True
        return {"ok": True, "message": "授權狀態已更新。"}

    def reverify(self):
        self.calls.append("reverify")
        return {"ok": True, "message": "授權狀態已更新。"}

    def deactivate(self):
        self.calls.append("deactivate")
        self.active = False
        return {"ok": True, "message": "授權狀態已更新。"}


class _BlockingBackend(_MockBackend):
    """Keeps each action waiting, like a slow server, until ``release`` is set."""

    def __init__(self):
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()
        self.threads: list[int] = []

    def _wait_for_server(self):
        self.threads.append(threading.get_ident())
        self.entered.set()
        assert self.release.wait(10)

    def activate(self, key: str):
        self._wait_for_server()
        return super().activate(key)

    def reverify(self):
        self._wait_for_server()
        return super().reverify()

    def deactivate(self):
        self._wait_for_server()
        return super().deactivate()


@pytest.fixture
def slow_backend():
    backend = _BlockingBackend()
    yield backend
    backend.release.set()  # also when an assertion failed first


def test_normalize_license_key_trims_and_collapses_whitespace():
    assert normalize_license_key("  ab  cd\t ") == "ab cd"
    assert normalize_license_key("") == ""


def test_missing_licensing_module_degrades_to_preview(qapp, monkeypatch):
    monkeypatch.setattr(
        "app.license_dialog.import_licensing_backend",
        lambda: None,
    )
    adapter = LicensingAdapter()
    snapshot = adapter.snapshot()
    assert snapshot.preview is True
    assert snapshot.status == "目前為全功能預覽模式"
    dialog = LicenseDialog(theme=LIGHT, adapter=adapter)
    badge = dialog.findChild(QLabel, "licenseStatusBadge")
    assert badge is not None
    assert badge.text() == "目前為全功能預覽模式"
    assert dialog.findChild(QPushButton, "licenseActivateButton").isEnabled() is False
    result = dialog.activate_license()
    assert result.ok is False
    assert "預覽模式" in dialog.findChild(QLabel, "licenseFeedback").text()
    dialog.close()


def test_import_licensing_backend_returns_real_manager():
    backend = import_licensing_backend()
    assert isinstance(backend, LicenseManager)
    assert callable(backend.load_cached_license)
    assert callable(backend.activate)
    assert callable(backend.validate)
    assert callable(backend.deactivate)


def test_activate_reverify_deactivate_with_mock_backend(qapp):
    backend = _MockBackend()
    dialog = LicenseDialog(theme=DARK, backend=backend)
    assert dialog.findChild(QPushButton, "licenseActivateButton").isEnabled() is True
    edit = dialog.findChild(QLineEdit, "licenseKeyEdit")
    edit.setText("  PRO-KEY-1  ")
    assert _run(qapp, dialog, dialog.activate_license) == "ok"
    assert backend.key == "PRO-KEY-1"
    assert edit.text() == ""
    assert dialog.findChild(QLabel, "licenseStatusBadge").text() == "已啟用"
    assert _run(qapp, dialog, dialog.reverify_license) == "ok"
    assert _run(qapp, dialog, dialog.deactivate_license) == "ok"
    assert backend.calls == ["activate", "reverify", "deactivate"]
    assert dialog.findChild(QLabel, "licenseStatusBadge").text() == "未啟用"
    dialog.close()


def test_empty_and_invalid_keys_show_inline_errors(qapp):
    backend = _MockBackend()
    dialog = LicenseDialog(theme=LIGHT, backend=backend)
    empty = dialog.activate_license()
    assert empty.ok is False
    assert dialog.findChild(QLabel, "licenseFeedback").text() == "請輸入授權金鑰"
    dialog.findChild(QLineEdit, "licenseKeyEdit").setText("BAD-KEY")
    assert _run(qapp, dialog, dialog.activate_license) == "error"
    assert "無效" in dialog.findChild(QLabel, "licenseFeedback").text()
    dialog.close()


def test_license_key_is_not_written_to_logs(qapp, caplog):
    backend = _MockBackend()
    dialog = LicenseDialog(theme=LIGHT, backend=backend)
    secret = "SUPER-SECRET-LICENSE-KEY"
    dialog.findChild(QLineEdit, "licenseKeyEdit").setText(secret)
    with caplog.at_level(logging.DEBUG):
        _run(qapp, dialog, dialog.activate_license)
    assert secret not in caplog.text
    dialog.close()


@pytest.mark.parametrize("action", ["activate", "reverify", "deactivate"])
def test_action_runs_on_a_worker_and_disables_the_controls(qapp, slow_backend, action):
    dialog = LicenseDialog(theme=LIGHT, backend=slow_backend)
    edit = dialog.findChild(QLineEdit, "licenseKeyEdit")
    edit.setText("PRO-KEY-1")
    buttons = [
        dialog.findChild(QPushButton, f"license{name}Button")
        for name in ("Activate", "Reverify", "Deactivate")
    ]
    busy_bar = dialog.findChild(QProgressBar, "licenseBusy")
    controls = [edit, *buttons]
    assert all(control.isEnabled() for control in controls)
    assert not busy_bar.isVisibleTo(dialog)

    dialog.findChild(QPushButton, f"license{action.capitalize()}Button").click()
    assert slow_backend.entered.wait(5)  # the click returned while the backend still waits
    assert not any(control.isEnabled() for control in controls)
    assert busy_bar.isVisibleTo(dialog)
    dialog.refresh_status()
    assert not any(control.isEnabled() for control in controls)
    getattr(dialog, f"{action}_license")()  # ignored while one is running

    slow_backend.release.set()
    assert _wait(qapp, lambda: all(control.isEnabled() for control in controls))
    assert QThreadPool.globalInstance().waitForDone(5000)
    assert not busy_bar.isVisibleTo(dialog)
    assert dialog.findChild(QLabel, "licenseFeedback").text() == "授權狀態已更新。"
    assert slow_backend.calls == [action]
    assert len(slow_backend.threads) == 1
    assert slow_backend.threads[0] != threading.get_ident()
    dialog.close()


def test_result_after_the_dialog_was_closed_is_ignored(qapp, slow_backend):
    dialog = LicenseDialog(theme=LIGHT, backend=slow_backend)
    dialog.show()
    dialog.activate_license()  # no key yet: leaves an error message to clear
    dialog.findChild(QLineEdit, "licenseKeyEdit").setText("PRO-KEY-1")
    dialog.activate_license()
    assert slow_backend.entered.wait(5)
    dialog.close()
    assert not dialog.isVisible()
    activate = dialog.findChild(QPushButton, "licenseActivateButton")
    assert not activate.isEnabled()  # closing does not end the request

    slow_backend.release.set()
    assert QThreadPool.globalInstance().waitForDone(5000)
    qapp.processEvents()
    assert slow_backend.active is True  # a refresh would now show 已啟用
    assert dialog.findChild(QLabel, "licenseStatusBadge").text() == "未啟用"
    assert dialog.findChild(QLabel, "licenseFeedback").text() == ""
    assert activate.isEnabled()


def test_reopening_during_an_action_brings_the_same_dialog_back(qapp, slow_backend, monkeypatch):
    monkeypatch.setattr("app.license_dialog.exec_with_focus_restore", lambda dialog: dialog.show())
    dialog = show_license_dialog(backend=slow_backend)
    activate = dialog.findChild(QPushButton, "licenseActivateButton")
    dialog.findChild(QLineEdit, "licenseKeyEdit").setText("PRO-KEY-1")
    activate.click()
    assert slow_backend.entered.wait(5)
    dialog.close()

    assert show_license_dialog(backend=slow_backend) is dialog
    assert dialog.isVisible()
    assert not activate.isEnabled()
    slow_backend.release.set()
    assert _wait(qapp, activate.isEnabled)
    assert slow_backend.calls == ["activate"]
    assert dialog.findChild(QLabel, "licenseStatusBadge").text() == "已啟用"
    assert dialog.findChild(QLabel, "licenseFeedback").text() == "授權狀態已更新。"
    dialog.close()

    fresh = show_license_dialog(backend=slow_backend)
    assert fresh is not dialog
    fresh.close()


def test_result_after_the_dialog_was_destroyed_is_harmless(qapp, slow_backend):
    dialog = LicenseDialog(theme=LIGHT, backend=slow_backend)
    dialog.show()
    dialog.reverify_license()
    assert slow_backend.entered.wait(5)
    delete(dialog)
    assert not isValid(dialog)

    slow_backend.release.set()
    assert QThreadPool.globalInstance().waitForDone(5000)
    qapp.processEvents()
    assert slow_backend.calls == ["reverify"]


def test_crash_on_the_worker_shows_the_generic_error(qapp, monkeypatch, caplog):
    def crash():
        raise RuntimeError("rejected SUPER-SECRET-LICENSE-KEY")

    adapter = LicensingAdapter(_MockBackend())
    monkeypatch.setattr(adapter, "reverify", crash)
    dialog = LicenseDialog(theme=LIGHT, adapter=adapter)
    with caplog.at_level(logging.DEBUG):
        assert _run(qapp, dialog, dialog.reverify_license) == "error"
    feedback = dialog.findChild(QLabel, "licenseFeedback").text()
    assert feedback == "無法完成授權操作，請稍後再試。"
    assert "SUPER-SECRET-LICENSE-KEY" not in caplog.text
    dialog.close()


def test_second_enter_while_busy_does_not_close_the_dialog(qapp, slow_backend):
    dialog = LicenseDialog(theme=LIGHT, backend=slow_backend)
    dialog.show()
    button = dialog.findChild(QPushButton, "licenseReverifyButton")
    button.setFocus()
    QTest.keyClick(button, Qt.Key.Key_Return)
    assert slow_backend.entered.wait(5)
    # A disabled button hands its focus on, and the next one is Close.
    QTest.keyClick(dialog.focusWidget(), Qt.Key.Key_Return)
    assert dialog.isVisible()

    slow_backend.release.set()
    assert _wait(qapp, button.isEnabled)
    assert dialog.focusWidget() is button
    assert slow_backend.calls == ["reverify"]
    dialog.close()


def test_license_dialog_light_and_dark_stylesheets(qapp):
    light = LicenseDialog(theme=LIGHT, adapter=LicensingAdapter(autoload=False))
    dark = LicenseDialog(theme=DARK, adapter=LicensingAdapter(autoload=False))
    assert LIGHT.window in light.styleSheet()
    assert DARK.window in dark.styleSheet()
    light.close()
    dark.close()


RAW_KEY = "38b1460a-5104-4067-a91d-77b872934d51"
INSTANCE_ID = "47596ad9-a811-4ebf-ac8a-03fc7b6d2a17"
INSTANCE_NAME = "MarkdownViewer (test-device)"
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
            "product_id": 4,
            "product_name": "Markdown Viewer Pro",
            "variant_id": 5,
            "variant_name": "Perpetual",
        },
    }
    if activated:
        payload["instance"] = {"id": INSTANCE_ID, "name": INSTANCE_NAME}
    return payload


def _validate_payload(*, valid: bool = True) -> dict:
    return {
        "valid": valid,
        "error": None,
        "license_key": {
            "id": 1,
            "status": "active" if valid else "inactive",
            "key": RAW_KEY,
            "expires_at": None,
        },
        "instance": {"id": INSTANCE_ID, "name": INSTANCE_NAME},
        "meta": {
            "store_id": 1,
            "product_id": 4,
            "product_name": "Markdown Viewer Pro",
            "variant_id": 5,
            "variant_name": "Perpetual",
        },
    }


def _deactivate_payload() -> dict:
    return {
        "deactivated": True,
        "error": None,
        "license_key": {"id": 1, "status": "inactive", "key": RAW_KEY},
        "meta": {"store_id": 1, "product_id": 4, "variant_id": 5},
    }


class _FakeTransport:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.responses: dict[str, object] = {}

    def set_json(self, path: str, payload: dict, status: int = 200) -> None:
        self.responses[path] = HttpResponse(
            status=status, body=json.dumps(payload).encode("utf-8")
        )

    def set_error(self, path: str, error: Exception) -> None:
        self.responses[path] = error

    def __call__(self, url: str, fields: dict[str, str] | object, timeout: float):
        self.calls.append(url)
        for suffix, response in self.responses.items():
            if url.endswith(suffix):
                if isinstance(response, Exception):
                    raise response
                return response
        raise AssertionError(f"unexpected license URL: {url}")


def _isolated_manager(tmp_path, transport: _FakeTransport):
    cache = LicenseCache(
        cache_path=tmp_path / "license.cache",
        secret_path=tmp_path / "license.hmac",
        protect=_protect,
        unprotect=_unprotect,
        use_windows_dpapi=True,
    )
    return LicenseManager(
        cache=cache,
        http_post=transport,
        clock=lambda: datetime(2026, 12, 22, 4, 0, tzinfo=timezone.utc),
        instance_name=INSTANCE_NAME,
    )


def test_default_adapter_binds_real_license_manager_not_preview():
    adapter = LicensingAdapter()
    assert adapter.available is True
    assert isinstance(adapter.backend, LicenseManager)
    snapshot = adapter.snapshot()
    assert snapshot.preview is False
    assert snapshot.available is True
    assert snapshot.status != "目前為全功能預覽模式"


def test_license_dialog_activates_against_real_manager(qapp, tmp_path, caplog):
    transport = _FakeTransport()
    transport.set_json(ACTIVATE_PATH, _activate_payload())
    transport.set_json(VALIDATE_PATH, _validate_payload())
    transport.set_json(DEACTIVATE_PATH, _deactivate_payload())
    manager = _isolated_manager(tmp_path, transport)
    adapter = LicensingAdapter(manager)
    assert adapter.snapshot().status == "尚未啟用"
    assert adapter.snapshot().preview is False

    dialog = LicenseDialog(theme=LIGHT, backend=manager)
    assert dialog.findChild(QLabel, "licenseStatusBadge").text() == "尚未啟用"
    assert dialog.findChild(QPushButton, "licenseActivateButton").isEnabled() is True
    dialog.findChild(QLineEdit, "licenseKeyEdit").setText(f"  {RAW_KEY}  ")
    with caplog.at_level(logging.DEBUG):
        assert _run(qapp, dialog, dialog.activate_license) == "ok"
    assert RAW_KEY not in caplog.text
    assert dialog.findChild(QLabel, "licenseStatusBadge").text() == "已啟用"
    labels = "\n".join(child.text() for child in dialog.findChildren(QLabel))
    assert INSTANCE_NAME in labels
    assert "Pro" in labels
    assert "Perpetual" in labels
    assert RAW_KEY not in labels
    assert manager.load_cached_license().ok is True
    assert manager.load_cached_license().instance_id == INSTANCE_ID

    assert _run(qapp, dialog, dialog.reverify_license) == "ok"
    assert any(url.endswith(VALIDATE_PATH) for url in transport.calls)
    assert dialog.findChild(QLabel, "licenseStatusBadge").text() == "已啟用"

    assert _run(qapp, dialog, dialog.deactivate_license) == "ok"
    assert any(url.endswith(DEACTIVATE_PATH) for url in transport.calls)
    assert dialog.findChild(QLabel, "licenseStatusBadge").text() == "尚未啟用"
    assert manager.load_cached_license().status == "unlicensed"
    dialog.close()


def test_license_dialog_rejects_invalid_key_from_real_manager(qapp, tmp_path):
    transport = _FakeTransport()
    transport.set_json(
        ACTIVATE_PATH,
        _activate_payload(activated=False, error="license_key not found"),
        status=404,
    )
    manager = _isolated_manager(tmp_path, transport)
    dialog = LicenseDialog(theme=LIGHT, backend=manager)
    dialog.findChild(QLineEdit, "licenseKeyEdit").setText(RAW_KEY)
    assert _run(qapp, dialog, dialog.activate_license) == "error"
    assert dialog.findChild(QLabel, "licenseStatusBadge").text() == "尚未啟用"
    assert manager.load_cached_license().ok is False
    dialog.close()


def test_license_dialog_keeps_pro_during_offline_reverify(qapp, tmp_path):
    transport = _FakeTransport()
    transport.set_json(ACTIVATE_PATH, _activate_payload())
    manager = _isolated_manager(tmp_path, transport)
    dialog = LicenseDialog(theme=LIGHT, backend=manager)
    dialog.findChild(QLineEdit, "licenseKeyEdit").setText(RAW_KEY)
    assert _run(qapp, dialog, dialog.activate_license) == "ok"
    transport.set_error(VALIDATE_PATH, LicenseError("network_error", "offline"))
    assert _run(qapp, dialog, dialog.reverify_license) == "ok"
    assert "離線" in dialog.findChild(QLabel, "licenseFeedback").text()
    assert dialog.findChild(QLabel, "licenseStatusBadge").text() == "已啟用"
    assert manager.load_cached_license().ok is True
    dialog.close()
