"""Unit tests for app.settings_dialog (pure-logic, no real GUI)."""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from app import edit_backend
from app import settings_dialog as settings_dialog_mod
from app.secret_store import load_deepl_key
from app.settings_dialog import SettingsDialog, _bool_from_qsettings

_ORG = "markdown-viewer"
_APP = "MarkdownViewer"


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def _clean_settings(tmp_path, monkeypatch):
    """Use an isolated INI file instead of the user's registry."""
    settings_path = tmp_path / "settings.ini"

    def isolated_settings(*_args, **_kwargs):
        return QSettings(str(settings_path), QSettings.Format.IniFormat)

    monkeypatch.setattr(settings_dialog_mod, "QSettings", isolated_settings)
    library_root = tmp_path / "Vault"

    class FakeStore:
        def load(self):
            return [type("Library", (), {"path": str(library_root)})()]

    monkeypatch.setattr(settings_dialog_mod, "DocumentLibraryStore", FakeStore)
    yield


# ── _bool_from_qsettings ───────────────────────────────────────────────

class TestBoolFromQSettings:
    def test_bool_true(self):
        assert _bool_from_qsettings(True) is True

    def test_bool_false(self):
        assert _bool_from_qsettings(False) is False

    def test_string_true(self):
        assert _bool_from_qsettings("1") is True
        assert _bool_from_qsettings("true") is True
        assert _bool_from_qsettings("yes") is True
        assert _bool_from_qsettings("on") is True

    def test_string_false(self):
        assert _bool_from_qsettings("0") is False
        assert _bool_from_qsettings("false") is False
        assert _bool_from_qsettings("no") is False
        assert _bool_from_qsettings("off") is False

    def test_string_other(self):
        # Any string not in the false-list is truthy
        assert _bool_from_qsettings("hello") is True


# ── SettingsDialog ──────────────────────────────────────────────────────

class TestSettingsDialogConstruction:
    def test_dialog_creates(self, qapp):
        dlg = SettingsDialog(None, current_theme="light", current_zoom=1.0)
        assert dlg.windowTitle() == "偏好設定"

    def test_tabs(self, qapp):
        dlg = SettingsDialog(None, current_theme="dark", current_zoom=1.25)
        # Find the QTabWidget
        tab_widget = None
        for child in dlg.children():
            if hasattr(child, "count") and hasattr(child, "tabText"):
                tab_widget = child
                break
        assert tab_widget is not None
        labels = [tab_widget.tabText(i) for i in range(tab_widget.count())]
        assert labels == ["外觀", "閱讀", "匯出", "行為", "翻譯", "關於"]

    def test_theme_dark_selected(self, qapp):
        dlg = SettingsDialog(None, current_theme="dark", current_zoom=1.0)
        assert dlg._theme_combo.currentData() == "dark"

    def test_theme_light_selected(self, qapp):
        dlg = SettingsDialog(None, current_theme="light", current_zoom=1.0)
        assert dlg._theme_combo.currentData() == "light"

    def test_zoom_125_selected(self, qapp):
        dlg = SettingsDialog(None, current_theme="light", current_zoom=1.25)
        assert dlg._zoom_combo.currentData() == pytest.approx(1.25, abs=0.01)

    def test_off_stop_zoom_shows_nearest_instead_of_100(self, qapp):
        dlg = SettingsDialog(None, current_theme="light", current_zoom=0.513)
        # 0.513 is below every offered stop; the lowest one (80%) is nearest.
        assert dlg._zoom_combo.currentData() == pytest.approx(0.8, abs=0.01)

    def test_note_folders_default_below_first_library(self, qapp, tmp_path):
        dlg = SettingsDialog(None)

        assert dlg._daily_notes_edit.text() == str(tmp_path / "Vault" / "Daily Notes")
        assert dlg._templates_folder_edit.text() == str(tmp_path / "Vault" / "Templates")

    def test_safe_source_editor_defaults_are_visible(self, qapp):
        dlg = SettingsDialog(None)

        assert dlg._edit_backend_combo.currentData() == edit_backend.SOURCE_BACKEND
        assert "原始 Markdown" in dlg._edit_backend_combo.currentText()
        assert (
            dlg._preview_dblclick_combo.currentData()
            == edit_backend.PREVIEW_DOUBLE_CLICK_INLINE
        )


class TestSettingsDialogAccept:
    """Simulate clicking OK by calling accept() directly."""

    def test_accept_populates_results(self, qapp):
        dlg = SettingsDialog(None, current_theme="light", current_zoom=1.0)
        # Switch to dark theme
        dlg._theme_combo.setCurrentIndex(1)  # dark
        # Pick 150% zoom
        idx_150 = next(
            i for i in range(dlg._zoom_combo.count())
            if round(dlg._zoom_combo.itemData(i) * 100) == 150
        )
        dlg._zoom_combo.setCurrentIndex(idx_150)
        # Set CSS path
        dlg._css_edit.setText("/some/test.css")
        # Uncheck update
        dlg._update_cb.setChecked(False)
        # Set PDF to Letter / landscape
        letter_idx = next(
            i for i in range(dlg._pdf_size_combo.count())
            if dlg._pdf_size_combo.itemData(i) == "Letter"
        )
        dlg._pdf_size_combo.setCurrentIndex(letter_idx)
        dlg._pdf_orient_combo.setCurrentIndex(1)  # landscape
        dlg._daily_notes_edit.setText("/notes/daily")
        dlg._daily_template_edit.setText("/templates/daily.md")
        dlg._templates_folder_edit.setText("/templates")

        dlg.accept()

        r = dlg.results
        assert r["theme"] == "dark"
        assert r["content_zoom"] == pytest.approx(1.5, abs=0.01)
        assert r["custom_css_path"] == "/some/test.css"
        assert r["update_check_enabled"] is False
        assert r["pdf_page_size"] == "Letter"
        assert r["pdf_orientation"] == "landscape"
        assert r["daily_notes_folder"] == "/notes/daily"
        assert r["daily_note_template"] == "/templates/daily.md"
        assert r["templates_folder"] == "/templates"

    def test_accept_persists_to_qsettings(self, qapp):
        dlg = SettingsDialog(None, current_theme="light", current_zoom=1.0)
        dlg._theme_combo.setCurrentIndex(1)  # dark
        dlg._excluded_folders_edit.setPlainText("ios\napp_flutter/generated\n")
        dlg.accept()

        s = settings_dialog_mod.QSettings(_ORG, _APP)
        assert s.value("theme") == "dark"
        assert s.value("excluded_folders") == "ios\napp_flutter/generated"

        reopened = SettingsDialog(None)
        assert reopened._excluded_folders_edit.toPlainText() == (
            "ios\napp_flutter/generated"
        )

    def test_office_defaults_can_be_chosen_and_persisted(self, qapp):
        dlg = SettingsDialog(None)
        office_index = dlg._edit_backend_combo.findData(
            edit_backend.WYSIWYG_BACKEND
        )
        dblclick_index = dlg._preview_dblclick_combo.findData(
            edit_backend.PREVIEW_DOUBLE_CLICK_WYSIWYG
        )
        dlg._edit_backend_combo.setCurrentIndex(office_index)
        dlg._preview_dblclick_combo.setCurrentIndex(dblclick_index)

        dlg.accept()
        reopened = SettingsDialog(None)

        assert (
            reopened._edit_backend_combo.currentData()
            == edit_backend.WYSIWYG_BACKEND
        )
        assert (
            reopened._preview_dblclick_combo.currentData()
            == edit_backend.PREVIEW_DOUBLE_CLICK_WYSIWYG
        )

    def test_results_empty_before_accept(self, qapp):
        dlg = SettingsDialog(None, current_theme="light", current_zoom=1.0)
        assert dlg.results == {}


class TestReadingPreferences:
    def test_old_width_and_spacing_survive_open_and_save(self, qapp):
        settings = settings_dialog_mod.QSettings(_ORG, _APP)
        settings.setValue("reading_width", "full")
        settings.setValue("reading_spacing", "relaxed")
        dlg = SettingsDialog(None)
        assert dlg._reading_preset_combo.currentData() == "custom"
        assert dlg._reading_width_combo.currentData() == "full"
        assert dlg._reading_spacing_combo.currentData() == "relaxed"
        dlg.accept()
        assert settings.value("reading_width") == "full"
        assert settings.value("reading_spacing") == "relaxed"

    def test_preset_updates_typography_and_retains_paper_choice(self, qapp):
        dlg = SettingsDialog(None)
        dlg._reading_paper_combo.setCurrentIndex(dlg._reading_paper_combo.findData("warm"))
        dlg._reading_preset_combo.setCurrentIndex(dlg._reading_preset_combo.findData("compact"))
        assert dlg._reading_font_size_spin.value() == 16
        assert dlg._reading_width_combo.currentData() == "compact"
        assert dlg._reading_spacing_combo.currentData() == "compact"
        assert dlg._reading_paper_combo.currentData() == "warm"
        assert not dlg._reading_width_spin.isEnabled()
        assert not dlg._reading_line_height_spin.isEnabled()
        dlg.accept()
        reopened = SettingsDialog(None)
        assert reopened._reading_preset_combo.currentData() == "compact"
        assert reopened._reading_paper_combo.currentData() == "warm"

    def test_custom_dimensions_and_font_persist_and_reopen(self, qapp):
        dlg = SettingsDialog(None)
        dlg._reading_font_size_spin.setValue(23)
        dlg._reading_font_combo.setCurrentIndex(dlg._reading_font_combo.findData("serif"))
        dlg._reading_width_combo.setCurrentIndex(dlg._reading_width_combo.findData("custom"))
        dlg._reading_spacing_combo.setCurrentIndex(dlg._reading_spacing_combo.findData("custom"))
        dlg._reading_width_spin.setValue(980)
        dlg._reading_line_height_spin.setValue(1.95)
        dlg._reading_paragraph_spin.setValue(1.2)
        assert dlg._reading_width_spin.isEnabled()
        assert dlg._reading_line_height_spin.isEnabled()
        assert dlg._reading_preset_combo.currentData() == "custom"
        dlg._reading_letter_spacing_spin.setValue(0.04)
        expected = dlg._reading_preferences()
        dlg.accept()
        assert SettingsDialog(None)._reading_preferences() == expected

    def test_cancel_does_not_save_reading_changes(self, qapp):
        dlg = SettingsDialog(None)
        dlg._reading_font_size_spin.setValue(28)
        dlg.reject()
        assert dlg.results == {}
        assert SettingsDialog(None)._reading_font_size_spin.value() == 18


class TestSettingsDialogPdfOrientation:
    """PDF orientation combo should disable when 'single' is selected."""

    def test_single_disables_orient(self, qapp):
        dlg = SettingsDialog(None, current_theme="light", current_zoom=1.0)
        # Find the index for "single"
        single_idx = next(
            i for i in range(dlg._pdf_size_combo.count())
            if dlg._pdf_size_combo.itemData(i) == "single"
        )
        dlg._pdf_size_combo.setCurrentIndex(single_idx)
        assert not dlg._pdf_orient_combo.isEnabled()

    def test_a4_enables_orient(self, qapp):
        dlg = SettingsDialog(None, current_theme="light", current_zoom=1.0)
        # First set to single, then back to A4
        single_idx = next(
            i for i in range(dlg._pdf_size_combo.count())
            if dlg._pdf_size_combo.itemData(i) == "single"
        )
        dlg._pdf_size_combo.setCurrentIndex(single_idx)
        a4_idx = next(
            i for i in range(dlg._pdf_size_combo.count())
            if dlg._pdf_size_combo.itemData(i) == "A4"
        )
        dlg._pdf_size_combo.setCurrentIndex(a4_idx)
        assert dlg._pdf_orient_combo.isEnabled()


class TestSettingsDialogTranslateTab:
    """Translation settings round-trip and gate the DeepL key field."""

    def test_defaults_when_nothing_stored(self, qapp):
        dlg = SettingsDialog(None, current_theme="light", current_zoom=1.0)
        assert dlg._translate_provider_combo.currentData() == "mymemory"
        assert dlg._translate_target_combo.currentData() == "zh-TW"

    def test_key_field_disabled_for_keyless_providers(self, qapp):
        dlg = SettingsDialog(None, current_theme="light", current_zoom=1.0)
        assert not dlg._deepl_key_edit.isEnabled()

    def test_key_field_enabled_for_deepl(self, qapp):
        dlg = SettingsDialog(None, current_theme="light", current_zoom=1.0)
        deepl_idx = next(
            i for i in range(dlg._translate_provider_combo.count())
            if dlg._translate_provider_combo.itemData(i) == "deepl"
        )
        dlg._translate_provider_combo.setCurrentIndex(deepl_idx)
        assert dlg._deepl_key_edit.isEnabled()

    def test_settings_round_trip(self, qapp):
        dlg = SettingsDialog(None, current_theme="light", current_zoom=1.0)
        google_idx = next(
            i for i in range(dlg._translate_provider_combo.count())
            if dlg._translate_provider_combo.itemData(i) == "google"
        )
        dlg._translate_provider_combo.setCurrentIndex(google_idx)
        en_idx = next(
            i for i in range(dlg._translate_target_combo.count())
            if dlg._translate_target_combo.itemData(i) == "en"
        )
        dlg._translate_target_combo.setCurrentIndex(en_idx)
        dlg._deepl_key_edit.setText("  secret:fx  ")
        dlg.accept()

        s = settings_dialog_mod.QSettings(_ORG, _APP)
        assert s.value("translate_provider") == "google"
        assert s.value("translate_target_lang") == "en"
        raw_key = str(s.value("translate_deepl_key") or "")
        if sys.platform == "win32":
            assert raw_key.startswith("dpapi:v1:")
            assert "secret:fx" not in raw_key
            assert load_deepl_key(s) == "secret:fx"
        else:
            assert raw_key == "secret:fx"
            assert load_deepl_key(s) == "secret:fx"

        reopened = SettingsDialog(None)
        assert reopened._translate_provider_combo.currentData() == "google"
        assert reopened._translate_target_combo.currentData() == "en"
        assert reopened._deepl_key_edit.text() == "secret:fx"
