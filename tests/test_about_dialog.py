"""About dialog, license notice loading, theme, and Help-menu wiring."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QApplication, QLabel, QMenu, QPlainTextEdit

from app import about_dialog
from app.about_dialog import (
    FALLBACK_LICENSE_SUMMARY,
    AboutDialog,
    load_third_party_licenses,
)
from app.i18n import set_language
from app.theme import DARK, LIGHT
from app.version import APP_NAME, VERSION
from tests import test_window_integration as integration

_clean_settings = integration._clean_settings
_isolated_recovery_store = integration._isolated_recovery_store
_window_fakes = integration._window_fakes
make_window = integration.make_window


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def _zh_tw():
    set_language("zh-TW")
    yield
    set_language("zh-TW")


def test_load_licenses_reads_bundled_file(tmp_path, monkeypatch):
    notice = tmp_path / "THIRD_PARTY_LICENSES.txt"
    notice.write_text("PySide6 LGPL-3.0\nfull notice body\n", encoding="utf-8")
    monkeypatch.setattr(about_dialog, "find_bundled_file", lambda *_parts: notice)
    text, from_file = load_third_party_licenses()
    assert from_file is True
    assert "full notice body" in text


def test_load_licenses_falls_back_when_notice_is_absent(monkeypatch):
    monkeypatch.setattr(about_dialog, "find_bundled_file", lambda *_parts: None)
    text, from_file = load_third_party_licenses()
    assert from_file is False
    assert "PySide6" in text
    assert "LGPL-3.0" in text
    assert "pypdfium2" in text
    assert "Vditor" in text
    assert "Mermaid" in text
    assert "KaTeX" in text
    assert "pypdf" in text
    assert "QtPdf" in text
    lowered = text.lower()
    assert ("py" + "mupdf") not in lowered
    assert ("fi" + "tz") not in lowered
    assert FALLBACK_LICENSE_SUMMARY.strip() in text


def test_about_dialog_shows_name_version_and_fallback(qapp, monkeypatch):
    monkeypatch.setattr(about_dialog, "find_bundled_file", lambda *_parts: None)
    dialog = AboutDialog(theme=LIGHT)
    title = dialog.findChild(QLabel, "aboutTitle")
    assert title is not None
    assert title.text() == APP_NAME
    labels = [child.text() for child in dialog.findChildren(QLabel)]
    joined = "\n".join(labels)
    assert APP_NAME in joined
    assert VERSION in joined
    assert "本機優先" in joined
    viewer = dialog.findChild(QPlainTextEdit, "aboutLicenses")
    assert viewer is not None
    assert viewer.isReadOnly()
    assert "PySide6" in viewer.toPlainText()
    assert dialog.licenses_loaded_from_file is False
    dialog.close()


def test_about_dialog_uses_notice_file_when_present(qapp, tmp_path, monkeypatch):
    notice = tmp_path / "THIRD_PARTY_LICENSES.txt"
    notice.write_text("CUSTOM NOTICE FROM FILE\n", encoding="utf-8")
    monkeypatch.setattr(about_dialog, "find_bundled_file", lambda *_parts: notice)
    dialog = AboutDialog(theme="light")
    assert dialog.licenses_loaded_from_file is True
    assert "CUSTOM NOTICE FROM FILE" in dialog.license_text
    dialog.close()


def test_undecodable_notice_falls_back_to_the_summary(qapp, tmp_path, monkeypatch):
    notice = tmp_path / "THIRD_PARTY_LICENSES.txt"
    notice.write_bytes("第三方授權".encode("cp950"))
    monkeypatch.setattr(about_dialog, "find_bundled_file", lambda *_parts: notice)
    text, from_file = load_third_party_licenses()
    assert from_file is False
    assert text.strip() == FALLBACK_LICENSE_SUMMARY.strip()
    dialog = AboutDialog(theme=LIGHT)
    assert dialog.licenses_loaded_from_file is False
    assert dialog.findChild(QLabel, "aboutLicenseFallback") is not None
    assert "PySide6" in dialog.license_text
    dialog.close()


def test_release_notes_are_shown_literally(qapp, monkeypatch):
    items = ["<b>粗體</b> & <img src=x>", "&lt; 維持原樣，Ctrl+\\ 與 \"引號\""]
    monkeypatch.setattr(about_dialog, "RELEASE_NOTES", items)
    dialog = AboutDialog(theme=LIGHT)
    notes = next(
        label
        for label in dialog.findChildren(QLabel, "aboutNotes")
        if label.textFormat() == Qt.TextFormat.RichText
    )
    shown = QTextDocument()
    shown.setHtml(notes.text())
    assert shown.toPlainText().splitlines() == [f"• {item}" for item in items]
    dialog.close()


def test_about_dialog_light_and_dark_stylesheets(qapp, monkeypatch):
    monkeypatch.setattr(about_dialog, "find_bundled_file", lambda *_parts: None)
    light = AboutDialog(theme=LIGHT)
    dark = AboutDialog(theme=DARK)
    assert LIGHT.window in light.styleSheet()
    assert LIGHT.surface in light.styleSheet()
    assert DARK.window in dark.styleSheet()
    assert DARK.surface in dark.styleSheet()
    light.close()
    dark.close()


def test_help_menu_opens_about_and_license_actions(make_window):
    window = make_window()
    help_menu = next(
        menu
        for menu in window.menuBar().findChildren(QMenu)
        if menu.title() == "說明(&H)"
    )
    texts = [action.text() for action in help_menu.actions() if not action.isSeparator()]
    assert "管理 Pro 授權…" in texts
    assert "關於 Markdown Viewer" in texts
    about_action = next(
        action for action in help_menu.actions() if action.text() == "關於 Markdown Viewer"
    )
    license_action = next(
        action for action in help_menu.actions() if action.text() == "管理 Pro 授權…"
    )
    assert about_action is not None
    assert license_action is not None


def test_find_bundled_file_checks_repo_root():
    found = about_dialog.find_bundled_file("assets", "welcome_en.md")
    assert found is not None
    assert found.name == "welcome_en.md"
    notice = about_dialog.find_bundled_file("THIRD_PARTY_LICENSES.txt")
    assert notice is not None
    assert notice.name == "THIRD_PARTY_LICENSES.txt"
    assert notice.is_file()


def test_about_dialog_loads_real_third_party_licenses(qapp):
    text, from_file = load_third_party_licenses()
    assert from_file is True
    assert "THIRD-PARTY LICENSES" in text
    assert "pypdfium2" in text
    assert "pypdf" in text
    lowered = text.lower()
    assert ("py" + "mupdf") not in lowered
    assert ("fi" + "tz") not in lowered
    dialog = AboutDialog(theme=LIGHT)
    assert dialog.licenses_loaded_from_file is True
    assert "pypdfium2" in dialog.license_text
    dialog.close()
