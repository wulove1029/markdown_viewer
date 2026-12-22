"""Quick-jump palette for headings in the document that is already open.

Visual pattern follows the command palette and quick-open dialog: a filter
field, a single list, and Up/Down/Enter/Esc. Matching keeps document order.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtWidgets import (
    QDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)

from .theme import LIGHT, Theme, collection_stylesheet

Heading = tuple[int, str, str | int]


def filter_headings(headings: list[Heading], query: str) -> list[Heading]:
    """Keep headings whose title or ``H<level>`` label contains every term.

    Order is the original document order. A blank query returns every heading.
    """
    terms = query.casefold().split()
    if not terms:
        return list(headings)
    matched: list[Heading] = []
    for heading in headings:
        level, title, _anchor = heading
        haystack = f"h{level} {title}".casefold()
        if all(term in haystack for term in terms):
            matched.append(heading)
    return matched


def heading_label(level: int, title: str) -> str:
    """Indent by heading depth and prefix the level so hierarchy stays visible."""
    try:
        depth = max(0, int(level) - 1)
    except (TypeError, ValueError):
        depth = 0
        level = 1
    indent = "    " * min(depth, 5)
    return f"{indent}H{level}  {title}"


class HeadingJumpDialog(QDialog):
    """Pick one heading from the active document and close."""

    def __init__(self, headings: list[Heading], theme: Theme | None = None, parent=None):
        super().__init__(parent)
        self._headings = list(headings)
        self._selected: str | int | None = None
        self._composing = False

        self.setWindowTitle("跳至標題")
        self.setModal(True)
        self.resize(580, 440)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self._input = QLineEdit()
        self._input.setPlaceholderText("輸入標題關鍵字…（↑↓ 選擇，Enter 跳轉，Esc 取消）")
        self._input.setClearButtonEnabled(True)
        self._input.setAccessibleName("篩選標題")
        self._list = QListWidget()
        self._list.setAccessibleName("文件標題")
        self._status = QLabel()
        self._status.setWordWrap(True)
        layout.addWidget(self._input)
        layout.addWidget(self._list, 1)
        layout.addWidget(self._status)

        self._input.textChanged.connect(self._refilter)
        self._input.installEventFilter(self)
        self._list.itemClicked.connect(lambda _item: self._accept_current())

        self._apply_theme(theme or LIGHT)
        self._refilter("")
        self._input.setFocus()

    def _apply_theme(self, theme: Theme) -> None:
        self.setStyleSheet(
            f"QDialog {{ background: {theme.window}; }}"
            f"QLineEdit {{ background: {theme.surface}; border: 1px solid {theme.border};"
            f" border-radius: 6px; color: {theme.text}; padding: 6px 10px; font-size: 14px; }}"
            f"QLineEdit:focus {{ border-color: {theme.accent}; }}"
            f"QLabel {{ color: {theme.text_muted}; }}"
        )
        self._list.setStyleSheet(collection_stylesheet(theme, "QListWidget"))

    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self._input and event.type() == QEvent.Type.InputMethod:
            if isinstance(event, QInputMethodEvent):
                self._composing = bool(event.preeditString())
        if obj is self._input and event.type() == QEvent.Type.KeyPress:
            # Let the IME commit the candidate. Accepting now would jump early.
            if self._composing:
                return False
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up) and self._list.count():
                row = self._list.currentRow()
                step = 1 if key == Qt.Key.Key_Down else -1
                nxt = row + step
                while 0 <= nxt < self._list.count():
                    item = self._list.item(nxt)
                    if item.flags() & Qt.ItemFlag.ItemIsEnabled:
                        self._list.setCurrentRow(nxt)
                        break
                    nxt += step
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._accept_current()
                return True
        return super().eventFilter(obj, event)

    def _refilter(self, text: str) -> None:
        previous = self._list.currentItem()
        selected = previous.data(Qt.ItemDataRole.UserRole) if previous else None
        self._list.clear()
        matched = filter_headings(self._headings, text)
        if not self._headings:
            self._add_placeholder("目前文件沒有標題")
            self._status.setText("這份文件沒有可跳轉的標題。")
            return
        if not matched:
            self._add_placeholder("沒有符合的標題")
            self._status.setText("沒有符合的標題，請換個關鍵字。")
            return
        for level, title, anchor in matched:
            item = QListWidgetItem(heading_label(level, title))
            item.setData(Qt.ItemDataRole.UserRole, anchor)
            item.setData(Qt.ItemDataRole.UserRole + 1, int(level))
            item.setToolTip(str(title))
            self._list.addItem(item)
            if anchor == selected:
                self._list.setCurrentItem(item)
        if self._list.count() and self._list.currentRow() < 0:
            self._list.setCurrentRow(0)
        self._status.setText(
            f"找到 {len(matched)} 個標題 · ↑↓ 選擇 · Enter 跳轉 · Esc 返回"
        )

    def _add_placeholder(self, text: str) -> None:
        item = QListWidgetItem(text)
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
        self._list.addItem(item)

    def _accept_current(self) -> None:
        item = self._list.currentItem()
        if item is None or not (item.flags() & Qt.ItemFlag.ItemIsEnabled):
            return
        anchor = item.data(Qt.ItemDataRole.UserRole)
        if anchor is None:
            return
        self._selected = anchor
        self.accept()

    def selected_anchor(self) -> str | int | None:
        return self._selected
