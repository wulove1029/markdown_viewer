"""Tests for the custom zh-TW / en i18n foundation."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QLabel

from app import i18n
from app.i18n import (
    UI_LANGUAGE_KEY,
    get_language,
    get_vditor_lang,
    get_web_strings,
    initialize_from_settings,
    resolve_language,
    set_language,
    t,
)

_ROOT = Path(__file__).resolve().parents[1]
_ORG = "markdown-viewer"
_APP = "MarkdownViewer"


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def _restore_language():
    # Default process language is zh-TW so existing UI tests keep Traditional
    # Chinese labels.  Restoring "system" would follow the host locale and
    # leak English into later tests on non-zh machines.
    set_language("zh-TW")
    yield
    set_language("zh-TW")


def _load_check_i18n():
    path = _ROOT / "scripts" / "check_i18n.py"
    spec = importlib.util.spec_from_file_location("check_i18n", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestResolveLanguage:
    def test_explicit_zh_tw_aliases(self):
        assert resolve_language("zh-TW") == "zh-TW"
        assert resolve_language("zh_TW") == "zh-TW"
        assert resolve_language("zh-Hant") == "zh-TW"

    def test_explicit_english_aliases(self):
        assert resolve_language("en") == "en"
        assert resolve_language("en-US") == "en"
        assert resolve_language("en_US") == "en"

    def test_invalid_falls_back_to_zh_tw(self):
        assert resolve_language("klingon") == "zh-TW"
        assert resolve_language("fr-FR") == "zh-TW"
        assert resolve_language("ja_JP") == "zh-TW"

    def test_system_zh_locale_maps_to_zh_tw(self, monkeypatch):
        for locale_name in ("zh_TW", "zh_HK", "zh_MO", "zh-Hant", "zh-Hant-TW"):
            monkeypatch.setattr(i18n, "system_locale_name", lambda name=locale_name: name)
            assert resolve_language("system") == "zh-TW"

    def test_system_non_zh_locale_maps_to_en(self, monkeypatch):
        for locale_name in ("en_US", "ja_JP", "de_DE", "zh_CN", "zh-Hans"):
            monkeypatch.setattr(i18n, "system_locale_name", lambda name=locale_name: name)
            assert resolve_language("system") == "en"

    def test_empty_setting_uses_system(self, monkeypatch):
        monkeypatch.setattr(i18n, "system_locale_name", lambda: "en_GB")
        assert resolve_language("") == "en"


class TestSetAndGetLanguage:
    def test_set_language_returns_resolved_code(self):
        assert set_language("en") == "en"
        assert get_language() == "en"
        assert set_language("zh-TW") == "zh-TW"
        assert get_language() == "zh-TW"

    def test_set_system_uses_locale(self, monkeypatch):
        monkeypatch.setattr(i18n, "system_locale_name", lambda: "en_US")
        assert set_language("system") == "en"
        assert get_language() == "en"
        assert i18n.get_language_setting() == "system"


class TestTranslate:
    def test_zh_tw_returns_existing_labels(self):
        set_language("zh-TW")
        assert t("settings.title") == "偏好設定"
        assert t("menu.file") == "檔案(&F)"
        assert t("menu.file.export_pdf") == "匯出 PDF…"

    def test_english_catalog(self):
        set_language("en")
        assert t("settings.title") == "Preferences"
        assert t("menu.file") == "File(&F)"

    def test_formatting(self):
        set_language("en")
        assert t("web.hello", name="Ada") == "Hello, Ada"
        set_language("zh-TW")
        assert t("web.hello", name="Ada") == "你好，Ada"

    def test_formatting_error_returns_template(self):
        set_language("en")
        assert t("web.hello") == "Hello, {name}"
        assert t("web.hello", other="x") == "Hello, {name}"

    def test_missing_key_falls_back_to_zh_tw_then_key(self):
        original = i18n._EN.pop("web.hello")
        try:
            set_language("en")
            assert t("web.hello") == "你好，{name}"
            assert t("no.such.key") == "no.such.key"
        finally:
            i18n._EN["web.hello"] = original

    def test_default_language_is_zh_tw(self):
        assert get_language() == "zh-TW"


class TestVditorAndWebStrings:
    def test_vditor_lang_mapping(self):
        assert get_vditor_lang("zh-TW") == "zh_TW"
        assert get_vditor_lang("zh_TW") == "zh_TW"
        assert get_vditor_lang("zh-Hant") == "zh_TW"
        assert get_vditor_lang("en") == "en_US"
        assert get_vditor_lang("en-US") == "en_US"
        assert get_vditor_lang("en_US") == "en_US"
        set_language("zh-TW")
        assert get_vditor_lang() == "zh_TW"
        set_language("en")
        assert get_vditor_lang() == "en_US"

    def test_web_strings_follow_language(self):
        zh = get_web_strings("zh-TW")
        en = get_web_strings("en")
        assert zh["web.hello"] == "你好，{name}"
        assert en["web.hello"] == "Hello, {name}"
        assert set(zh) == set(en)
        set_language("en")
        assert get_web_strings()["web.language"] == "en"


class TestCatalogParity:
    def test_key_sets_match(self):
        tables = i18n.catalogs()
        assert set(tables["zh-TW"]) == set(tables["en"])

    def test_placeholders_match_and_values_are_non_empty(self):
        tables = i18n.catalogs()
        for key, zh_value in tables["zh-TW"].items():
            en_value = tables["en"][key]
            assert zh_value.strip()
            assert en_value.strip()
            assert i18n.placeholder_names(zh_value) == i18n.placeholder_names(en_value)

    def test_check_script_reports_ok(self):
        module = _load_check_i18n()
        assert module.collect_issues() == []
        completed = subprocess.run(
            [sys.executable, str(_ROOT / "scripts" / "check_i18n.py")],
            check=False,
            capture_output=True,
            text=True,
        )
        assert completed.returncode == 0
        assert "OK" in completed.stdout

    def test_check_script_detects_mismatch(self, monkeypatch):
        module = _load_check_i18n()
        broken = i18n.catalogs()
        broken["en"] = dict(broken["en"])
        broken["en"].pop("settings.title")
        broken["en"]["web.hello"] = "Hello"
        broken["zh-TW"] = dict(broken["zh-TW"])
        broken["zh-TW"]["settings.ok"] = "   "
        monkeypatch.setattr(module, "catalogs", lambda: broken, raising=False)
        # collect_issues imports catalogs from app.i18n at call time.
        monkeypatch.setattr(i18n, "catalogs", lambda: broken)
        issues = module.collect_issues()
        joined = "\n".join(issues)
        assert "settings.title" in joined
        assert "placeholder mismatch" in joined
        assert "empty zh-TW value" in joined


class TestUiLanguageSettings:
    def test_default_ui_language_is_system(self, qapp, tmp_path, monkeypatch):
        from app import settings_dialog as settings_dialog_mod
        from app.settings_dialog import SettingsDialog

        settings_path = tmp_path / "settings.ini"

        def isolated_settings(*_args, **_kwargs):
            return QSettings(str(settings_path), QSettings.Format.IniFormat)

        monkeypatch.setattr(settings_dialog_mod, "QSettings", isolated_settings)

        class FakeStore:
            def load(self):
                return []

        monkeypatch.setattr(settings_dialog_mod, "DocumentLibraryStore", FakeStore)
        dlg = SettingsDialog(None, current_theme="light", current_zoom=1.0)
        assert dlg._language_combo.currentData() == "system"
        labels = [
            dlg._language_combo.itemText(i) for i in range(dlg._language_combo.count())
        ]
        assert labels == ["系統預設", "繁體中文", "English"]
        hint = dlg.findChild(QLabel, "uiLanguageRestartHint")
        assert hint is not None
        assert "重新啟動" in hint.text()
        dlg.accept()
        stored = isolated_settings().value(UI_LANGUAGE_KEY)
        assert stored == "system"

    def test_ui_language_persists_english(self, qapp, tmp_path, monkeypatch):
        from app import settings_dialog as settings_dialog_mod
        from app.settings_dialog import SettingsDialog

        settings_path = tmp_path / "settings.ini"

        def isolated_settings(*_args, **_kwargs):
            return QSettings(str(settings_path), QSettings.Format.IniFormat)

        monkeypatch.setattr(settings_dialog_mod, "QSettings", isolated_settings)

        class FakeStore:
            def load(self):
                return []

        monkeypatch.setattr(settings_dialog_mod, "DocumentLibraryStore", FakeStore)
        dlg = SettingsDialog(None)
        dlg._language_combo.setCurrentIndex(dlg._language_combo.findData("en"))
        dlg.accept()
        assert isolated_settings().value(UI_LANGUAGE_KEY) == "en"
        reopened = SettingsDialog(None)
        assert reopened._language_combo.currentData() == "en"

    def test_initialize_from_settings_reads_ui_language(self, tmp_path):
        settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
        settings.setValue(UI_LANGUAGE_KEY, "en")
        assert initialize_from_settings(settings) == "en"
        assert get_language() == "en"
        settings.setValue(UI_LANGUAGE_KEY, "system")
        initialize_from_settings(settings)
        assert i18n.get_language_setting() == "system"

    def test_explicit_preference_overrides_system_locale(self, tmp_path, monkeypatch):
        monkeypatch.setattr(i18n, "system_locale_name", lambda: "en_US")
        settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
        settings.setValue(UI_LANGUAGE_KEY, "zh-TW")
        assert initialize_from_settings(settings) == "zh-TW"
        assert get_language() == "zh-TW"
        monkeypatch.setattr(i18n, "system_locale_name", lambda: "zh_TW")
        settings.setValue(UI_LANGUAGE_KEY, "en")
        assert initialize_from_settings(settings) == "en"
        assert get_language() == "en"

    def test_missing_preference_uses_system_locale(self, tmp_path, monkeypatch):
        monkeypatch.setattr(i18n, "system_locale_name", lambda: "zh_HK")
        settings = QSettings(str(tmp_path / "fresh.ini"), QSettings.Format.IniFormat)
        assert initialize_from_settings(settings) == "zh-TW"
        monkeypatch.setattr(i18n, "system_locale_name", lambda: "zh_CN")
        fresh = QSettings(str(tmp_path / "fresh-cn.ini"), QSettings.Format.IniFormat)
        assert initialize_from_settings(fresh) == "en"


class TestWysiwygHostI18n:
    def test_default_host_html_keeps_zh_tw(self):
        from app.wysiwyg_view import WysiwygView

        set_language("zh-TW")
        html = WysiwygView._host_html(None, lang="zh_TW")  # type: ignore[arg-type]
        assert 'lang: "zh_TW"' in html
        assert "MarkdownViewerI18n.configure" in html
        assert '<html lang="zh-Hant">' in html

    def test_english_host_html_uses_en_us(self):
        from app.wysiwyg_view import WysiwygView

        set_language("en")
        html = WysiwygView._host_html(None, lang=get_vditor_lang())  # type: ignore[arg-type]
        assert "en_US" in html
        assert "<html lang=\"en\">" in html
        assert "Hello, {name}" in html

    def test_bridge_asset_exists(self):
        bridge = (_ROOT / "assets" / "i18n_bridge.js").read_text(encoding="utf-8")
        assert "MarkdownViewerI18n" in bridge
        assert "configure" in bridge
