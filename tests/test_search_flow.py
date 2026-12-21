"""Extracted in-document search flow keeps window hooks and editor buffers."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest

from app import search_flow
from app import window as window_mod
from tests import test_editor_data_safety as safety
from tests.test_editor_data_safety import _enter_markdown_editor

_isolated_editor_dependencies = safety._isolated_editor_dependencies
make_data_safety_window = safety.make_data_safety_window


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


def test_window_keeps_search_delegates_and_search_line_edit_widget(
    make_data_safety_window,
):
    window = make_data_safety_window()
    assert window._search_style() == search_flow.search_style(window)
    assert isinstance(window._search_input, search_flow.SearchLineEdit)
    assert isinstance(window._ed_find, search_flow.SearchLineEdit)
    assert window._toggle_search.__func__ is window_mod.MainWindow._toggle_search
    assert window._editor_find.__func__ is window_mod.MainWindow._editor_find


def test_monkeypatched_window_find_hooks_still_run(make_data_safety_window, monkeypatch):
    window = make_data_safety_window()
    calls = []
    monkeypatch.setattr(
        window_mod.MainWindow,
        "_editor_find",
        lambda self, backward=False: calls.append(backward) or True,
    )
    window._editor_find_next()
    window._editor_find_prev()
    assert calls == [False, True]


def test_editor_find_leaves_text_and_undo_stack_intact(
    make_data_safety_window, tmp_path
):
    path = tmp_path / "note.md"
    path.write_text("# Title\n\nalpha beta alpha\n", encoding="utf-8")
    window = make_data_safety_window()
    _enter_markdown_editor(window, path)

    cursor = window._editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    cursor.insertText("gamma")
    window._editor.setTextCursor(cursor)
    assert window._editor.document().isUndoAvailable()

    before = _snapshot_editor(window)
    window._toggle_search()
    window._ed_find.setText("alpha")
    window._update_editor_match_count()
    assert window._ed_count.text() == "2 筆"
    assert window._editor_find(False) is True
    assert window._editor.textCursor().selectedText() == "alpha"
    window._editor_find_next()
    window._editor_find_prev()
    _assert_editor_unchanged(window, before)

    window._ed_case.setChecked(True)
    window._ed_find.setText("ALPHA")
    window._update_editor_match_count()
    assert window._ed_count.text() == "找不到"
    _assert_editor_unchanged(window, before)

    window._close_editor_search()
    _assert_editor_unchanged(window, before)


def test_preview_document_search_does_not_touch_editor_buffer(
    make_data_safety_window, tmp_path
):
    path = tmp_path / "preview.md"
    path.write_text("# Preview\n\nneedle here\n", encoding="utf-8")
    window = make_data_safety_window()
    window.open_path(str(path))
    assert window._edit_mode is False
    before = _snapshot_editor(window)

    window._toggle_search()
    assert not window._search_bar.isHidden()
    window._search_input.setText("needle")
    window._search_next()
    window._search_prev()
    window._close_search()
    _assert_editor_unchanged(window, before)


def test_search_line_edit_shift_enter_and_escape(qapp):
    edit = search_flow.SearchLineEdit()
    previous = []
    cancelled = []
    submitted = []
    edit.previous_requested.connect(lambda: previous.append(True))
    edit.cancel_requested.connect(lambda: cancelled.append(True))
    edit.returnPressed.connect(lambda: submitted.append(True))
    edit.show()
    edit.setFocus()
    QTest.keyClick(edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    QTest.keyClick(edit, Qt.Key.Key_Return)
    QTest.keyClick(edit, Qt.Key.Key_Escape)
    assert previous == [True]
    assert submitted == [True]
    assert cancelled == [True]
    edit.close()
    edit.deleteLater()
