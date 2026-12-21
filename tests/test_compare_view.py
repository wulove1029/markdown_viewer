"""Read-only compare pane lifecycle, live snapshots, and UI wiring."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QTextDocument
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPlainTextEdit, QWidget

from app import compare_view
from app.shortcuts import WINDOW_SHORTCUTS, shortcut_by_id
from tests import test_window_integration as integration

_clean_settings = integration._clean_settings
_FakePdfView = integration._FakePdfView
_FakeRenderer = integration._FakeRenderer
_isolated_recovery_store = integration._isolated_recovery_store
_window_fakes = integration._window_fakes
make_window = integration.make_window
md_files = integration.md_files


def _patch_compare_views(monkeypatch):
    created = {"renderer": 0, "pdf": 0}

    def renderer_factory():
        created["renderer"] += 1
        return _FakeRenderer()

    def pdf_factory():
        created["pdf"] += 1
        return _FakePdfView()

    monkeypatch.setattr(compare_view, "create_renderer_view", renderer_factory)
    monkeypatch.setattr(compare_view, "create_pdf_view", pdf_factory)
    return created


def _enter_editor(window, path: Path) -> QTextDocument:
    window.open_path(str(path))
    if not window._edit_mode:
        window._toggle_edit_mode()
    assert window._edit_mode is True
    return window._editor.document()


def test_startup_does_not_create_compare_pane_or_secondary_views(
    make_window, monkeypatch
):
    created = _patch_compare_views(monkeypatch)
    window = make_window()
    assert window._compare_pane is None
    assert window._compare_open is False
    assert created == {"renderer": 0, "pdf": 0}
    assert window.findChild(QWidget, "comparePane") is None
    assert window._compare_split is not None
    assert window._compare_split.indexOf(window._workspace) == 0


def test_open_creates_renderer_lazily_and_close_releases_it(
    make_window, md_files, monkeypatch, qapp
):
    created = _patch_compare_views(monkeypatch)
    window = make_window()
    first, _second = md_files
    window.open_path(str(first))
    assert created["renderer"] == 0

    window._toggle_compare_pane()
    qapp.processEvents()
    pane = window._compare_pane
    assert pane is not None
    assert window._compare_open is True
    assert created["renderer"] == 1
    assert pane.renderer_view is not None
    assert pane.has_secondary_view() is True

    window._close_compare_pane()
    qapp.processEvents()
    assert window._compare_open is False
    assert pane.isHidden()
    assert pane.renderer_view is None
    assert pane.has_secondary_view() is False


def test_compare_pane_is_read_only_and_does_not_mutate_tab_state(
    make_window, md_files, monkeypatch, qapp
):
    _patch_compare_views(monkeypatch)
    window = make_window()
    first, second = md_files
    document = _enter_editor(window, first)
    window.open_path(str(second))
    before = compare_view.snapshot_tab_state(window)
    editor_document = window._editor.document()
    tab_documents = {
        key: state.get("editor_document")
        for key, state in window._tab_state.items()
    }

    window._open_tab_in_compare(str(first))
    qapp.processEvents()
    pane = window._compare_pane
    assert pane is not None
    assert pane.findChildren(QPlainTextEdit) == [] or all(
        view.isReadOnly() for view in pane.findChildren(QPlainTextEdit)
    )
    assert window._editor.document() is editor_document
    assert compare_view.snapshot_tab_state(window) == before
    for key, original in tab_documents.items():
        assert window._tab_state[key].get("editor_document") is original
    assert document.toPlainText() == first.read_text(encoding="utf-8")


def test_same_file_compare_refreshes_from_debounced_contents_change(
    make_window, md_files, monkeypatch, qapp
):
    _patch_compare_views(monkeypatch)
    window = make_window()
    first, _second = md_files
    document = _enter_editor(window, first)
    window._open_tab_in_compare(str(first))
    qapp.processEvents()
    pane = window._compare_pane
    renderer = pane.renderer_view
    assert renderer is not None
    initial = list(renderer.text_renders)
    assert initial
    assert initial[-1]["text"] == document.toPlainText()

    document.setPlainText("# First\n\nLive edit")
    document.setModified(True)
    qapp.processEvents()
    assert renderer.text_renders[-1]["text"] != "# First\n\nLive edit"
    QTest.qWait(compare_view.DEBOUNCE_MS + 80)
    qapp.processEvents()
    assert renderer.text_renders[-1]["text"] == "# First\n\nLive edit"
    assert pane.unsaved is True
    assert pane._badge.isHidden() is False
    assert pane._badge.text() == compare_view.UNSAVED_BADGE


def test_different_open_tab_shows_unsaved_snapshot_and_badge(
    make_window, md_files, monkeypatch, qapp
):
    _patch_compare_views(monkeypatch)
    window = make_window()
    first, second = md_files
    document = _enter_editor(window, first)
    document.setPlainText("# First\n\nUnsaved alpha")
    document.setModified(True)
    window.open_path(str(second))
    qapp.processEvents()

    window._open_tab_in_compare(str(first))
    qapp.processEvents()
    pane = window._compare_pane
    renderer = pane.renderer_view
    assert renderer is not None
    assert renderer.text_renders[-1]["text"] == "# First\n\nUnsaved alpha"
    assert pane.unsaved is True
    assert pane._badge.isHidden() is False
    assert pane._badge.text() == "未儲存內容"
    parked = window._tab_state[str(first)]["editor_document"]
    assert parked.toPlainText() == "# First\n\nUnsaved alpha"


def test_sync_scroll_toggle_defaults_off(make_window, md_files, monkeypatch, qapp):
    _patch_compare_views(monkeypatch)
    window = make_window()
    first, _second = md_files
    window.open_path(str(first))
    window._toggle_compare_pane()
    qapp.processEvents()
    pane = window._compare_pane
    assert pane.sync_scroll_enabled is False
    assert pane._sync_button.isChecked() is False
    pane._sync_button.setChecked(True)
    assert pane.sync_scroll_enabled is True
    pane._sync_button.setChecked(False)
    assert pane.sync_scroll_enabled is False


def test_unsafe_and_missing_paths_show_status_without_views(
    make_window, tmp_path, monkeypatch, qapp
):
    created = _patch_compare_views(monkeypatch)
    window = make_window()
    window._toggle_compare_pane()
    qapp.processEvents()
    pane = window._compare_pane

    pane.open_path(r"\\server\share\secret.md")
    assert "網路" in pane.status_message
    assert created["renderer"] == 0

    missing = tmp_path / "missing.md"
    pane.open_path(str(missing))
    assert "找不到" in pane.status_message

    binary = tmp_path / "photo.png"
    binary.write_bytes(b"\x89PNG")
    pane.open_path(str(binary))
    assert "不支援" in pane.status_message
    assert created["renderer"] == 0
    assert created["pdf"] == 0


def test_menu_tab_context_and_shortcuts_are_wired(make_window, md_files, monkeypatch):
    _patch_compare_views(monkeypatch)
    window = make_window()
    first, _second = md_files
    window.open_path(str(first))

    view_labels = [
        action.text().split("\t")[0]
        for action in window._view_menu.actions()
        if not action.isSeparator()
    ]
    assert "切換右側對照視窗" in view_labels
    assert "關閉右側對照視窗" in view_labels
    assert window._compare_close_action.isEnabled() is False

    menu = window._build_tab_context_menu(0)
    labels = [action.text() for action in menu.actions() if not action.isSeparator()]
    assert "在右側對照開啟" in labels

    portable = QKeySequence.SequenceFormat.PortableText
    registered = {
        QKeySequence(sequence).toString(portable)
        for spec in WINDOW_SHORTCUTS
        for sequence in spec.sequences
    }
    assert QKeySequence("Ctrl+\\").toString(portable) in registered
    assert shortcut_by_id("view.compare_toggle").sequences == ("Ctrl+\\",)
    assert shortcut_by_id("view.compare_focus").sequences == ("F6",)
    sequences = [
        sequence
        for spec in WINDOW_SHORTCUTS
        for sequence in spec.sequences
    ]
    assert sequences.count("Ctrl+\\") == 1
    assert sequences.count("F6") == 1

    focus_shortcuts = [
        shortcut
        for shortcut in window._registered_shortcuts
        if shortcut.property("commandId") == "view.compare_focus"
    ]
    assert focus_shortcuts
    assert all(not shortcut.isEnabled() for shortcut in focus_shortcuts)

    window._toggle_compare_pane()
    assert window._compare_open is True
    assert window._compare_close_action.isEnabled() is True
    assert all(shortcut.isEnabled() for shortcut in focus_shortcuts)

    window._toggle_compare_focus()
    window._close_compare_pane()
    assert window._compare_open is False
    assert all(not shortcut.isEnabled() for shortcut in focus_shortcuts)


def test_escape_closes_compare_pane_and_returns_focus(
    make_window, md_files, monkeypatch, qapp
):
    _patch_compare_views(monkeypatch)
    window = make_window()
    first, _second = md_files
    window.open_path(str(first))
    window.show()
    window._toggle_compare_pane()
    qapp.processEvents()
    pane = window._compare_pane
    pane.setFocus(Qt.FocusReason.OtherFocusReason)
    QTest.keyClick(pane, Qt.Key.Key_Escape)
    qapp.processEvents()
    assert window._compare_open is False
    assert pane.isHidden()
