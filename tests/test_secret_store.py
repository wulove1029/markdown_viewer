"""Tests for DeepL API key DPAPI storage and plaintext migration."""

from __future__ import annotations

import base64
import logging
import os
import sys
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from app import secret_store, translation_flow
from app import settings_dialog as settings_dialog_mod
from app.secret_store import STORAGE_PREFIX, load_deepl_key, save_deepl_key
from app.settings_dialog import SettingsDialog
from app.translate import DEEPL_KEY

_ORG = "markdown-viewer"
_APP = "MarkdownViewer"
_SECRET = "secret:fx"
_FAKE_PREFIX = b"fake-dpapi:"


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def ini_settings(tmp_path):
    path = tmp_path / "settings.ini"
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    return settings, path


@pytest.fixture
def fake_windows_dpapi(monkeypatch):
    """Exercise the Windows storage path on any OS with a reversible stub."""

    def protect(data: bytes) -> bytes:
        return _FAKE_PREFIX + data[::-1]

    def unprotect(data: bytes) -> bytes:
        if not data.startswith(_FAKE_PREFIX):
            raise OSError("stub decrypt failed")
        return data[len(_FAKE_PREFIX) :][::-1]

    monkeypatch.setattr(secret_store, "_is_windows", lambda: True)
    monkeypatch.setattr(secret_store, "_protect_bytes", protect)
    monkeypatch.setattr(secret_store, "_unprotect_bytes", unprotect)
    return protect, unprotect


def _raw(settings: QSettings) -> str:
    return str(settings.value(DEEPL_KEY, "") or "")


def test_empty_or_missing_value_returns_empty(ini_settings):
    settings, _path = ini_settings
    assert load_deepl_key(settings) == ""
    settings.setValue(DEEPL_KEY, "")
    assert load_deepl_key(settings) == ""


@pytest.mark.skipif(sys.platform != "win32", reason="real DPAPI requires Windows")
def test_windows_dpapi_round_trip(ini_settings):
    settings, _path = ini_settings
    save_deepl_key(settings, f"  {_SECRET}  ")
    settings.sync()
    stored = _raw(settings)
    assert stored.startswith(STORAGE_PREFIX)
    assert _SECRET not in stored
    assert load_deepl_key(settings) == _SECRET


def test_mocked_windows_round_trip(ini_settings, fake_windows_dpapi):
    settings, _path = ini_settings
    save_deepl_key(settings, _SECRET)
    stored = _raw(settings)
    assert stored.startswith(STORAGE_PREFIX)
    assert _SECRET not in stored
    assert load_deepl_key(settings) == _SECRET


@pytest.mark.skipif(sys.platform != "win32", reason="real DPAPI requires Windows")
def test_windows_ini_file_contains_no_plaintext(ini_settings):
    settings, path = ini_settings
    save_deepl_key(settings, _SECRET)
    settings.sync()
    text = path.read_text(encoding="utf-8")
    assert _SECRET not in text
    assert STORAGE_PREFIX in text


def test_mocked_windows_ini_file_contains_no_plaintext(ini_settings, fake_windows_dpapi):
    settings, path = ini_settings
    save_deepl_key(settings, _SECRET)
    settings.sync()
    text = path.read_text(encoding="utf-8")
    assert _SECRET not in text
    assert STORAGE_PREFIX in text


def test_legacy_plaintext_migrates_on_windows_load(ini_settings, fake_windows_dpapi):
    settings, _path = ini_settings
    settings.setValue(DEEPL_KEY, _SECRET)
    settings.sync()
    synced = {"called": False}
    original_sync = settings.sync

    def tracking_sync():
        synced["called"] = True
        original_sync()

    settings.sync = tracking_sync  # type: ignore[method-assign]
    assert load_deepl_key(settings) == _SECRET
    stored = _raw(settings)
    assert stored.startswith(STORAGE_PREFIX)
    assert _SECRET not in stored
    assert synced["called"] is True
    assert load_deepl_key(settings) == _SECRET


@pytest.mark.parametrize("value", ["", "   ", "\t"])
def test_saving_empty_or_whitespace_removes_key(ini_settings, value):
    settings, _path = ini_settings
    settings.setValue(DEEPL_KEY, _SECRET)
    save_deepl_key(settings, value)
    settings.sync()
    assert settings.contains(DEEPL_KEY) is False
    assert load_deepl_key(settings) == ""


def test_corrupted_ciphertext_degrades_without_leaking(
    ini_settings, fake_windows_dpapi, caplog
):
    settings, _path = ini_settings
    blob = STORAGE_PREFIX + base64.b64encode(b"not-a-valid-blob").decode("ascii")
    settings.setValue(DEEPL_KEY, blob)
    settings.sync()
    with caplog.at_level(logging.WARNING, logger="app.secret_store"):
        assert load_deepl_key(settings) == ""
    assert _raw(settings) == blob
    joined = " ".join(record.getMessage() for record in caplog.records)
    assert _SECRET not in joined
    assert blob not in joined
    assert "not-a-valid-blob" not in joined


def test_invalid_base64_degrades_and_preserves_value(
    ini_settings, fake_windows_dpapi, caplog
):
    settings, _path = ini_settings
    blob = STORAGE_PREFIX + "!!!not-base64!!!"
    settings.setValue(DEEPL_KEY, blob)
    with caplog.at_level(logging.WARNING, logger="app.secret_store"):
        assert load_deepl_key(settings) == ""
    assert _raw(settings) == blob
    joined = " ".join(record.getMessage() for record in caplog.records)
    assert blob not in joined


def test_non_windows_plaintext_fallback_and_one_time_warning(
    ini_settings, monkeypatch, caplog
):
    settings, _path = ini_settings
    monkeypatch.setattr(secret_store, "_is_windows", lambda: False)
    monkeypatch.setattr(secret_store, "_warned_plaintext_fallback", False)
    with caplog.at_level(logging.WARNING, logger="app.secret_store"):
        save_deepl_key(settings, _SECRET)
        save_deepl_key(settings, _SECRET)
    assert _raw(settings) == _SECRET
    assert load_deepl_key(settings) == _SECRET
    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.WARNING
    ]
    assert len(warnings) == 1
    assert _SECRET not in warnings[0]


def test_non_windows_dpapi_value_returns_empty_and_preserves(
    ini_settings, monkeypatch, caplog
):
    settings, _path = ini_settings
    monkeypatch.setattr(secret_store, "_is_windows", lambda: False)
    blob = STORAGE_PREFIX + base64.b64encode(b"cipher-bytes").decode("ascii")
    settings.setValue(DEEPL_KEY, blob)
    with caplog.at_level(logging.WARNING, logger="app.secret_store"):
        assert load_deepl_key(settings) == ""
    assert _raw(settings) == blob
    joined = " ".join(record.getMessage() for record in caplog.records)
    assert blob not in joined
    assert "cipher-bytes" not in joined
    assert _SECRET not in joined


def test_dialog_results_do_not_contain_plaintext_key(qapp, tmp_path, monkeypatch):
    settings_path = tmp_path / "settings.ini"

    def isolated_settings(*_args, **_kwargs):
        return QSettings(str(settings_path), QSettings.Format.IniFormat)

    monkeypatch.setattr(settings_dialog_mod, "QSettings", isolated_settings)
    library_root = tmp_path / "Vault"

    class FakeStore:
        def load(self):
            return [type("Library", (), {"path": str(library_root)})()]

    monkeypatch.setattr(settings_dialog_mod, "DocumentLibraryStore", FakeStore)

    dlg = SettingsDialog(None, current_theme="light", current_zoom=1.0)
    dlg._deepl_key_edit.setText(f"  {_SECRET}  ")
    dlg.accept()

    assert DEEPL_KEY not in dlg.results
    assert _SECRET not in dlg.results.values()
    assert dlg.results["translate_deepl_key_changed"] is True
    stored = str(isolated_settings().value(DEEPL_KEY, "") or "")
    if sys.platform == "win32":
        assert stored.startswith(STORAGE_PREFIX)
        assert _SECRET not in stored
        assert load_deepl_key(isolated_settings()) == _SECRET
    else:
        assert stored == _SECRET


def test_dialog_keeps_unreadable_ciphertext_when_key_unchanged(
    qapp, tmp_path, monkeypatch, fake_windows_dpapi
):
    settings_path = tmp_path / "settings.ini"
    blob = STORAGE_PREFIX + base64.b64encode(b"broken").decode("ascii")

    def isolated_settings(*_args, **_kwargs):
        return QSettings(str(settings_path), QSettings.Format.IniFormat)

    seed = isolated_settings()
    seed.setValue(DEEPL_KEY, blob)
    seed.sync()

    monkeypatch.setattr(settings_dialog_mod, "QSettings", isolated_settings)
    library_root = tmp_path / "Vault"

    class FakeStore:
        def load(self):
            return [type("Library", (), {"path": str(library_root)})()]

    monkeypatch.setattr(settings_dialog_mod, "DocumentLibraryStore", FakeStore)

    dlg = SettingsDialog(None, current_theme="light", current_zoom=1.0)
    assert dlg._deepl_key_edit.text() == ""
    dlg.accept()
    assert str(isolated_settings().value(DEEPL_KEY, "") or "") == blob
    assert dlg.results["translate_deepl_key_changed"] is False


def test_translation_flow_loads_decrypted_plaintext_key(
    qapp, tmp_path, monkeypatch, fake_windows_dpapi
):
    settings_path = tmp_path / "settings.ini"

    def isolated_settings(*_args, **_kwargs):
        return QSettings(str(settings_path), QSettings.Format.IniFormat)

    seed = isolated_settings()
    save_deepl_key(seed, _SECRET)
    seed.sync()
    stored = str(seed.value(DEEPL_KEY, "") or "")
    assert stored.startswith(STORAGE_PREFIX)
    assert _SECRET not in stored

    captured: dict[str, str] = {}

    def fake_start(request_id, selection, **kwargs):
        captured["api_key"] = kwargs["api_key"]

    monkeypatch.setattr(translation_flow, "QSettings", isolated_settings)
    monkeypatch.setattr(translation_flow, "cached_translation", lambda *args: None)
    monkeypatch.setattr(translation_flow, "start_translation", fake_start)

    dummy = SimpleNamespace(
        _translate_request_id=0,
        _ensure_translate_dialog=lambda: SimpleNamespace(
            start=lambda *args: None,
            show=lambda: None,
            raise_=lambda: None,
            activateWindow=lambda: None,
        ),
        _on_translation_done=lambda *args: None,
        _on_translation_failed=lambda *args: None,
    )
    translation_flow.run_translation(dummy, "hello", "deepl", "zh-TW")
    assert captured["api_key"] == _SECRET
