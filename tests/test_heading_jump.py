"""Heading quick-jump palette: filter order, empty state, and keyboard."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QWidget

from app.heading_jump import HeadingJumpDialog, filter_headings, heading_label
from app.reading_navigation import show_heading_jump
from app.theme import LIGHT

HEADINGS = [
    (1, "指南", "guide"),
    (2, "安裝", "install"),
    (3, "Windows", "windows"),
    (2, "使用", "usage"),
]


def test_filter_keeps_document_order_and_blank_query_is_complete():
    assert filter_headings(HEADINGS, "") == HEADINGS
    assert filter_headings(HEADINGS, "   ") == HEADINGS
    assert filter_headings(HEADINGS, "win") == [(3, "Windows", "windows")]
    assert filter_headings(HEADINGS, "h2") == [
        (2, "安裝", "install"),
        (2, "使用", "usage"),
    ]
    assert [item[2] for item in filter_headings(HEADINGS, "安 使")] == []
    assert filter_headings([], "標題") == []
    assert heading_label(1, "指南").startswith("H1")
    assert heading_label(3, "Windows").startswith("        H3")


def test_dialog_empty_document_and_keyword_filter(qapp):
    empty = HeadingJumpDialog([], LIGHT)
    try:
        empty.show()
        qapp.processEvents()
        assert empty._list.count() == 1
        assert empty._list.item(0).text() == "目前文件沒有標題"
        assert not (empty._list.item(0).flags() & Qt.ItemFlag.ItemIsEnabled)
        QTest.keyClick(empty._input, Qt.Key.Key_Return)
        assert empty.result() != QDialog.DialogCode.Accepted
        assert empty.selected_anchor() is None
    finally:
        empty.close()

    dialog = HeadingJumpDialog(HEADINGS, LIGHT)
    try:
        dialog.show()
        qapp.processEvents()
        assert dialog._list.count() == 4
        assert dialog._list.item(0).text().startswith("H1")
        assert dialog._list.item(2).data(Qt.ItemDataRole.UserRole) == "windows"
        dialog._input.setText("使用")
        qapp.processEvents()
        assert dialog._list.count() == 1
        assert dialog._list.item(0).data(Qt.ItemDataRole.UserRole) == "usage"
        dialog._input.setText("沒有")
        assert dialog._list.item(0).text() == "沒有符合的標題"
        QTest.keyClick(dialog._input, Qt.Key.Key_Return)
        assert dialog.selected_anchor() is None
    finally:
        dialog.close()


def test_dialog_keyboard_skips_ime_preedit(qapp):
    dialog = HeadingJumpDialog(HEADINGS, LIGHT)
    try:
        dialog.show()
        qapp.processEvents()
        composing = QInputMethodEvent("安裝", [])
        qapp.sendEvent(dialog._input, composing)
        QTest.keyClick(dialog._input, Qt.Key.Key_Return)
        assert dialog.selected_anchor() is None
        assert dialog.isVisible()

        qapp.sendEvent(dialog._input, QInputMethodEvent("", []))
        QTest.keyClick(dialog._input, Qt.Key.Key_Down)
        QTest.keyClick(dialog._input, Qt.Key.Key_Down)
        assert dialog._list.currentRow() == 2
        QTest.keyClick(dialog._input, Qt.Key.Key_Return)
        assert dialog.result() == QDialog.DialogCode.Accepted
        assert dialog.selected_anchor() == "windows"
    finally:
        dialog.close()


def test_show_heading_jump_uses_existing_scroll_hook(qapp, monkeypatch):
    class Toc:
        def entries(self):
            return list(HEADINGS)

    class Panel:
        toc = Toc()

    class Window(QWidget):
        def __init__(self):
            super().__init__()
            self._panel = Panel()
            self._theme = LIGHT
            self.scrolled = []

        def _scroll_to_anchor(self, anchor):
            self.scrolled.append(anchor)

    window = Window()

    def accept_first(dialog):
        dialog._list.setCurrentRow(1)
        dialog._accept_current()
        return int(dialog.result())

    monkeypatch.setattr(
        "app.reading_navigation.exec_with_focus_restore", accept_first
    )
    show_heading_jump(window)
    assert window.scrolled == ["install"]

    def cancel(_dialog):
        return int(QDialog.DialogCode.Rejected)

    monkeypatch.setattr("app.reading_navigation.exec_with_focus_restore", cancel)
    show_heading_jump(window)
    assert window.scrolled == ["install"]
