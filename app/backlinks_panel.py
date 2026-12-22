"""Backlinks panel: linked notes and unlinked mentions of the current document."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from .theme import LIGHT, Theme, collection_stylesheet
from .unlinked_mentions import UnlinkedMention, is_unsafe_mention_path

_ROLE_KIND = Qt.ItemDataRole.UserRole
_ROLE_PATH = Qt.ItemDataRole.UserRole + 1
_ROLE_LINE = Qt.ItemDataRole.UserRole + 2


class BacklinksPanel(QWidget):
    def __init__(self, on_file_selected, parent=None, on_mention_selected=None):
        super().__init__(parent)
        self._on_file_selected = on_file_selected
        self._on_mention_selected = on_mention_selected
        self._theme = LIGHT

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._list = QListWidget()
        self._list.setObjectName("backlinksList")
        self._list.itemClicked.connect(self._on_clicked)
        layout.addWidget(self._list)

        self.apply_theme(LIGHT)
        self.set_backlinks([])

    def set_mention_handler(self, handler) -> None:
        self._on_mention_selected = handler

    def apply_theme(self, theme: Theme):
        self._theme = theme
        self.setStyleSheet(f"background: {theme.surface};")
        self._list.setStyleSheet(collection_stylesheet(theme, "QListWidget"))

    def set_backlinks(self, paths: list[str]):
        self.set_links(paths, [])

    def set_links(self, paths: list[str], mentions: list[UnlinkedMention] | None = None):
        self._list.clear()
        self._add_header("已連結反向連結")
        if not paths:
            self._add_placeholder("沒有反向連結")
        else:
            for path in paths:
                item = QListWidgetItem(Path(path).name)
                item.setData(_ROLE_KIND, "backlink")
                item.setData(_ROLE_PATH, path)
                item.setToolTip(path)
                self._list.addItem(item)
        self._add_header("未連結提及")
        rows = list(mentions or [])
        if not rows:
            self._add_placeholder("沒有未連結提及")
            return
        for mention in rows:
            label = f"{Path(mention.path).name}:{mention.line}  {mention.snippet}"
            item = QListWidgetItem(label)
            item.setData(_ROLE_KIND, "mention")
            item.setData(_ROLE_PATH, mention.path)
            item.setData(_ROLE_LINE, mention.line)
            item.setToolTip(f"{mention.path}:{mention.line}\n{mention.snippet}")
            self._list.addItem(item)

    def clear(self):
        self.set_links([], [])

    def _add_header(self, text: str) -> None:
        item = QListWidgetItem(text)
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
        item.setData(_ROLE_KIND, "header")
        self._list.addItem(item)

    def _add_placeholder(self, text: str) -> None:
        item = QListWidgetItem(text)
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
        item.setData(_ROLE_KIND, "placeholder")
        self._list.addItem(item)

    def _on_clicked(self, item: QListWidgetItem):
        kind = item.data(_ROLE_KIND)
        path = item.data(_ROLE_PATH)
        if not path or is_unsafe_mention_path(path):
            return
        if kind == "mention":
            line = item.data(_ROLE_LINE) or 1
            handler = self._on_mention_selected or self._on_file_selected
            if self._on_mention_selected is not None:
                self._on_mention_selected(path, int(line))
            elif Path(path).exists():
                handler(path)
            return
        if kind == "backlink" and Path(path).exists():
            self._on_file_selected(path)
