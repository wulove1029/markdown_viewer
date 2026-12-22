"""Pro license dialog fallback, mock backend flows, and key handling."""

from __future__ import annotations

import logging
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton

from app.i18n import set_language
from app.license_dialog import (
    LicenseDialog,
    LicensingAdapter,
    import_licensing_backend,
    normalize_license_key,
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


def test_import_licensing_backend_returns_none_when_absent():
    assert import_licensing_backend() is None


def test_activate_reverify_deactivate_with_mock_backend(qapp):
    backend = _MockBackend()
    dialog = LicenseDialog(theme=DARK, backend=backend)
    assert dialog.findChild(QPushButton, "licenseActivateButton").isEnabled() is True
    edit = dialog.findChild(QLineEdit, "licenseKeyEdit")
    edit.setText("  PRO-KEY-1  ")
    result = dialog.activate_license()
    assert result.ok is True
    assert backend.key == "PRO-KEY-1"
    assert dialog.findChild(QLabel, "licenseStatusBadge").text() == "已啟用"
    assert dialog.reverify_license().ok is True
    assert dialog.deactivate_license().ok is True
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
    invalid = dialog.activate_license()
    assert invalid.ok is False
    assert "無效" in dialog.findChild(QLabel, "licenseFeedback").text()
    dialog.close()


def test_license_key_is_not_written_to_logs(qapp, caplog):
    backend = _MockBackend()
    dialog = LicenseDialog(theme=LIGHT, backend=backend)
    secret = "SUPER-SECRET-LICENSE-KEY"
    dialog.findChild(QLineEdit, "licenseKeyEdit").setText(secret)
    with caplog.at_level(logging.DEBUG):
        dialog.activate_license()
    assert secret not in caplog.text
    dialog.close()


def test_license_dialog_light_and_dark_stylesheets(qapp):
    light = LicenseDialog(theme=LIGHT, adapter=LicensingAdapter(autoload=False))
    dark = LicenseDialog(theme=DARK, adapter=LicensingAdapter(autoload=False))
    assert LIGHT.window in light.styleSheet()
    assert DARK.window in dark.styleSheet()
    light.close()
    dark.close()
