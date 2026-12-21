"""Extracted menu flow keeps window hooks, action wiring, and editor buffers."""

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu

from app import menu_flow
from app import window as window_mod
from app.shortcuts import WINDOW_SHORTCUTS
from tests import test_editor_data_safety as safety
from tests import test_window_integration as integration
from tests.test_editor_data_safety import _enter_markdown_editor

_isolated_editor_dependencies = safety._isolated_editor_dependencies
make_data_safety_window = safety.make_data_safety_window
_clean_settings = integration._clean_settings
_isolated_recovery_store = integration._isolated_recovery_store
_window_fakes = integration._window_fakes
make_window = integration.make_window
md_files = integration.md_files


def _snapshot_editor(window):
    document = window._editor.document()
    return {
        "document": document,
        "text": document.toPlainText(),
        "modified": document.isModified(),
        "undo": document.availableUndoSteps(),
        "redo": document.availableRedoSteps(),
        "undo_available": document.isUndoAvailable(),
    }


def _assert_editor_unchanged(window, before):
    document = window._editor.document()
    assert document is before["document"]
    assert document.toPlainText() == before["text"]
    assert document.isModified() is before["modified"]
    assert document.availableUndoSteps() == before["undo"]
    assert document.availableRedoSteps() == before["redo"]
    assert document.isUndoAvailable() is before["undo_available"]


def _menu_titles(window):
    return [action.text() for action in window.menuBar().actions()]


def _file_menu_texts(window):
    file_menu = next(
        menu
        for menu in window.menuBar().findChildren(QMenu)
        if menu.title() == "檔案(&F)"
    )
    return [action.text() for action in file_menu.actions() if not action.isSeparator()]


def test_window_keeps_menu_delegates(make_window):
    window = make_window()
    assert window._build_menu_bar.__func__ is window_mod.MainWindow._build_menu_bar
    assert window._build_file_menu.__func__ is window_mod.MainWindow._build_file_menu
    assert window._build_format_menu.__func__ is window_mod.MainWindow._build_format_menu
    assert (
        window._update_native_edit_actions.__func__
        is window_mod.MainWindow._update_native_edit_actions
    )
    assert (
        window._update_format_menu_actions.__func__
        is window_mod.MainWindow._update_format_menu_actions
    )
    assert (
        window._build_tab_context_menu.__func__
        is window_mod.MainWindow._build_tab_context_menu
    )
    assert (
        window._insert_recent_resource.__func__
        is window_mod.MainWindow._insert_recent_resource
    )
    assert window._theme_action.text()
    assert window._format_menu_actions["bold"].property("formatAction") == "bold"
    window._theme_action.setText("tmp")
    menu_flow.refresh_theme_action(window)
    assert window._theme_action.text() == "切換為深色模式"


def test_menu_construction_wires_actions_and_command_ids(make_window):
    window = make_window()
    assert _menu_titles(window) == [
        "檔案(&F)",
        "編輯(&E)",
        "格式(&O)",
        "檢視(&V)",
        "工具(&T)",
        "設定(&S)",
        "說明(&H)",
    ]
    file_texts = _file_menu_texts(window)
    assert "開啟…" in "".join(file_texts) or any(
        text.startswith("開啟") for text in file_texts
    )
    assert any(text.startswith("匯出 PDF") for text in file_texts)
    assert any(text.startswith("匯出 Word") for text in file_texts)
    assert any(text.startswith("匯出 HTML") for text in file_texts)
    assert any("可攜式 HTML" in text for text in file_texts)
    assert window._theme_action.text() == "切換為深色模式"
    assert window._view_menu is not None
    assert window._update_action.text() == "檢查更新…"
    assert window._source_edit_action.property("commandId") == "edit.toggle"
    assert window._office_edit_action.property("commandId") == "edit.toggle_wysiwyg"

    actions = [
        action
        for action in window.findChildren(window_mod.QAction)
        if action.data() in {spec.command_id for spec in WINDOW_SHORTCUTS}
    ]
    found = {action.data() for action in actions}
    assert {spec.command_id for spec in WINDOW_SHORTCUTS} <= found
    for spec in WINDOW_SHORTCUTS:
        action = next(item for item in actions if item.data() == spec.command_id)
        assert action.shortcut().isEmpty()
        assert action.text().endswith(f"\t{spec.menu_hint}")


def test_menu_enablement_follows_document_kind_and_theme(
    make_window, md_files, tmp_path
):
    markdown, _second = md_files
    text_file = tmp_path / "plain.txt"
    text_file.write_text("plain text", encoding="utf-8")
    window = make_window()

    window._update_native_edit_actions()
    window._update_format_menu_actions()
    assert not window._source_edit_action.isEnabled()
    assert not window._format_menu.isEnabled()

    window.open_path(str(markdown))
    window._update_native_edit_actions()
    assert window._source_edit_action.isEnabled()
    assert window._source_split_action.isEnabled()
    assert window._office_edit_action.isEnabled()

    window._toggle_edit_mode()
    window._update_format_menu_actions()
    assert window._format_menu.isEnabled()
    assert window._format_menu_actions["bold"].isEnabled()

    window.open_path(str(text_file))
    window._update_native_edit_actions()
    window._update_format_menu_actions()
    assert not window._source_edit_action.isEnabled()
    assert not window._format_menu.isEnabled()

    window._toggle_theme()
    assert window._theme_name == "dark"
    assert window._theme_action.text() == "切換為淺色模式"
    window._toggle_theme()
    assert window._theme_action.text() == "切換為深色模式"


def test_recent_resource_state_updates_without_replacing_editor_document(
    make_data_safety_window, tmp_path
):
    note = tmp_path / "note.md"
    image = tmp_path / "assets" / "dot.png"
    image.parent.mkdir()
    image.write_bytes(b"png")
    note.write_text("# Title\n", encoding="utf-8")
    window = make_data_safety_window()
    _enter_markdown_editor(window, note)
    before = _snapshot_editor(window)

    window._record_recent_resource("![dot](assets/dot.png)")
    entries = window._recent_resource_entries()
    assert len(entries) == 1
    assert entries[0].kind == "image"
    assert entries[0].label == "dot"
    _assert_editor_unchanged(window, before)

    window._record_recent_resource("![dot](assets/dot.png)")
    assert len(window._recent_resource_entries()) == 1
    _assert_editor_unchanged(window, before)


def test_monkeypatched_window_menu_hooks_still_run(make_window, monkeypatch):
    window = make_window()
    built = []
    monkeypatch.setattr(
        window_mod.MainWindow,
        "_build_tab_context_menu",
        lambda self, idx: built.append(idx) or window_mod.QMenu(self),
    )
    window._tab_bar.addTab("one.md")
    window._tab_bar.setTabData(0, "one.md")
    # tabAt needs a real position; call the builder hook the show helper uses.
    menu = window._build_tab_context_menu(0)
    assert built == [0]
    assert isinstance(menu, window_mod.QMenu)

    calls = []
    monkeypatch.setattr(
        window_mod.MainWindow,
        "_update_native_edit_actions",
        lambda self: calls.append("native"),
    )
    window._edit_menu.aboutToShow.emit()
    assert calls == ["native"]


def test_tab_context_menu_and_export_actions_keep_window_callbacks(
    make_window, tmp_path
):
    window = make_window()
    paths = []
    for index in range(2):
        path = tmp_path / f"tab-{index}.md"
        path.write_text(f"# {index}", encoding="utf-8")
        paths.append(path)
        window.open_path(str(path))

    menu = window._build_tab_context_menu(0)
    labels = [action.text() for action in menu.actions() if not action.isSeparator()]
    assert labels == [
        "固定分頁",
        "關閉分頁",
        "關閉其他分頁",
        "關閉右側分頁",
        "在右側對照開啟",
        "移至新視窗",
    ]
    close_right = next(
        action for action in menu.actions() if action.text() == "關閉右側分頁"
    )
    assert close_right.isEnabled() is True
    close_right.trigger()
    assert window._tab_bar.count() == 1
    assert window._tab_bar.tabData(0) == str(paths[0])

    export_labels = [
        action.text().split("\t")[0]
        for action in window.findChildren(QAction)
        if action.text().startswith("匯出")
    ]
    assert "匯出 PDF…" in export_labels
    assert "匯出 PPT…" in export_labels
    assert "匯出 Word…" in export_labels
    assert "匯出 HTML…" in export_labels
    assert "匯出為可攜式 HTML（單檔）…" in export_labels


def test_format_context_refresh_checks_menu_actions_and_leaves_buffer(
    make_data_safety_window, tmp_path
):
    note = tmp_path / "format.md"
    note.write_text("alpha beta\n", encoding="utf-8")
    window = make_data_safety_window()
    _enter_markdown_editor(window, note)
    before = _snapshot_editor(window)

    window._on_format_context_changed(["bold", "italic"])
    assert window._format_menu_actions["bold"].isChecked()
    assert window._format_menu_actions["italic"].isChecked()
    assert not window._format_menu_actions["link"].isChecked()
    _assert_editor_unchanged(window, before)
