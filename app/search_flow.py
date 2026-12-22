"""In-document search and find-bar orchestration delegated from MainWindow.

Window contract: owns the preview/PDF/editor search widgets, current document
kind, renderer/PDF view, and editor buffer; provides theme, stack, status bar,
and document-open hooks. The original window methods remain callbacks, so
signals, shortcuts, and test doubles retain their existing names.
QTextDocument stays the editor source of truth: find/replace operate on the
live editor document and do not introduce a second buffer.
"""

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import edit_backend
from .file_types import document_kind
from .theme import menu_stylesheet, svg_icon


class SearchLineEdit(QLineEdit):
    """Search input whose Shift+Enter binding is distinct from Enter."""

    previous_requested = Signal()
    cancel_requested = Signal()

    def __init__(self, *, previous_enabled: bool = True, parent=None):
        super().__init__(parent)
        self._previous_enabled = previous_enabled

    def keyPressEvent(self, event):
        modifiers = event.modifiers()
        if (
            event.key() == Qt.Key.Key_Escape
            and modifiers == Qt.KeyboardModifier.NoModifier
        ):
            self.cancel_requested.emit()
            event.accept()
            return
        if (
            self._previous_enabled
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and modifiers & Qt.KeyboardModifier.ShiftModifier
            and not modifiers
            & (
                Qt.KeyboardModifier.ControlModifier
                | Qt.KeyboardModifier.AltModifier
                | Qt.KeyboardModifier.MetaModifier
            )
        ):
            self.previous_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


def search_style(self) -> str:
    return f"""
QWidget#searchBar {{
    background: {self._theme.window};
    border-bottom: 1px solid {self._theme.border};
}}
QWidget#searchBar QWidget:!QMenu {{
    background: transparent;
}}
{menu_stylesheet(self._theme)}
QWidget#searchBar QLineEdit {{
    background: {self._theme.surface};
    border: 1px solid {self._theme.border};
    border-radius: 6px;
    color: {self._theme.text};
    min-height: 30px;
    padding: 2px 10px;
    selection-background-color: {self._theme.accent_soft};
    selection-color: {self._theme.text};
}}
QWidget#searchBar QLineEdit:hover {{
    border-color: {self._theme.accent};
}}
QWidget#searchBar QLineEdit:focus {{
    border-color: {self._theme.accent};
    background: {self._theme.surface};
}}
QWidget#searchBar QPushButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    color: {self._theme.text_muted};
    min-width: 36px;
    min-height: 36px;
    padding: 0;
}}
QWidget#searchBar QPushButton:hover {{
    background: {self._theme.surface_hover};
    border-color: {self._theme.surface_hover};
    color: {self._theme.text};
}}
QWidget#searchBar QPushButton:focus {{
    border-color: {self._theme.accent};
}}
QWidget#searchBar QPushButton:pressed {{
    background: {self._theme.surface_active};
    border-color: {self._theme.accent};
}}
QWidget#searchBar QLabel {{
    background: transparent;
    color: {self._theme.text_muted};
    font-size: 12px;
    padding: 0 4px;
}}
"""


def build_search_bar(self) -> QWidget:
    bar = QWidget()
    bar.setObjectName("searchBar")
    bar.setFixedHeight(48)

    layout = QHBoxLayout(bar)
    layout.setContentsMargins(10, 5, 8, 5)
    layout.setSpacing(4)

    self._search_input = SearchLineEdit()
    self._search_input.setPlaceholderText("搜尋目前文件")
    self._search_input.setSizePolicy(
        QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
    )
    self._search_input.textChanged.connect(self._on_search_text_changed)
    self._search_input.returnPressed.connect(self._search_next)
    self._search_input.previous_requested.connect(self._search_prev)
    self._search_input.cancel_requested.connect(self._close_search)

    self._search_count = QLabel("")

    self._search_prev_btn = self._search_button(
        "上一個結果 (Shift+Enter)", self._search_prev
    )
    self._search_next_btn = self._search_button(
        "下一個結果 (Enter)", self._search_next
    )
    self._search_close_btn = self._search_button(
        "關閉搜尋 (Esc)", self._close_search
    )

    self._search_prev_btn.setIcon(
        svg_icon("chevron-left", self._theme.text_muted, 18)
    )
    self._search_next_btn.setIcon(
        svg_icon("chevron-right", self._theme.text_muted, 18)
    )
    self._search_close_btn.setIcon(svg_icon("x", self._theme.text_muted, 18))

    layout.addWidget(self._search_input)
    layout.addWidget(self._search_count)
    layout.addWidget(self._search_prev_btn)
    layout.addWidget(self._search_next_btn)
    layout.addWidget(self._search_close_btn)
    return bar


def search_button(self, tooltip: str, callback) -> QPushButton:
    button = QPushButton()
    button.setFixedSize(36, 36)
    button.setIconSize(QSize(18, 18))
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(callback)
    return button


def toggle_search(self):
    if self._edit_mode:
        if self._active_edit_backend == edit_backend.WYSIWYG_BACKEND:
            if self._wysiwyg_view is not None:
                self._wysiwyg_view.open_find()
            return
        self._toggle_editor_search()
        return
    if not self._current_file:
        return
    if self._search_bar.isHidden():
        self._search_bar.show()
        self._set_search_escape_enabled(True)
        self._search_input.setFocus()
        self._search_input.selectAll()
    else:
        self._close_search()


def open_global_search(self):
    if not self._sidebar_open:
        self._do_toggle(0)
    self._panel.show_search()


def open_global_replace(self):
    open_global_search(self)
    search = getattr(self._panel, "search", None)
    if search is not None and hasattr(search, "show_replace"):
        search.show_replace()


def wire_global_replace(self):
    search = getattr(self._panel, "search", None)
    if search is None or not hasattr(search, "set_open_buffers_provider"):
        return
    search.set_replace_folder_provider(lambda: _replace_folder(self))
    search.set_open_buffers_provider(lambda: _replace_open_buffers(self))
    search.set_replaced_handler(
        lambda path, mode: _on_global_replaced(self, path, mode)
    )


def _replace_folder(self):
    browser = getattr(self._panel, "file_browser", None)
    selected = browser.selected_directory() if browser is not None else None
    if selected is not None:
        return selected
    current = self._current_file
    if current is not None:
        return Path(current).parent
    return None


def _replace_open_buffers(self):
    from .global_replace import OpenBuffer

    buffers = []
    active = self._active_path
    live_wysiwyg = bool(
        active
        and self._edit_mode
        and self._active_edit_backend == edit_backend.WYSIWYG_BACKEND
    )
    for path, state in self._tab_state.items():
        if document_kind(path) not in {"markdown", "text"}:
            continue
        document = state.get("editor_document")
        if path == active and live_wysiwyg:
            buffers.append(OpenBuffer(Path(path), wysiwyg_unsynced=True))
            continue
        if isinstance(document, QTextDocument):
            buffers.append(
                OpenBuffer(
                    Path(path),
                    document=document,
                    encoding=str(state.get("editing_encoding") or "utf-8"),
                    newline=str(state.get("editing_newline") or "\n"),
                )
            )
        else:
            buffers.append(OpenBuffer(Path(path)))
    return buffers


def _on_global_replaced(self, path: str, mode: str):
    target = str(Path(path))
    if mode == "disk":
        signature = self._file_signature(Path(path))
        state = self._tab_state.get(target)
        if isinstance(state, dict) and not isinstance(
            state.get("editor_document"), QTextDocument
        ):
            state["source_signature"] = signature
        if self._active_path == target:
            self._loaded_signature = signature
            self._rearm_watch()
            if not self._edit_mode and self._current_kind == "markdown":
                self._reload_preview()
    elif mode == "document" and self._active_path == target:
        self._update_dirty_ui()
        self._update_preview()
    refresher = getattr(self, "_refresh_tab_labels", None)
    if callable(refresher):
        refresher()


def open_global_search_result(
    self, filepath: str, query: str, line_number: int, *, _snapshot_ready: bool = False
):
    target = str(Path(filepath))
    if not _snapshot_ready and (
        self._wysiwyg_snapshot_busy or
        (self._edit_mode and self._active_edit_backend == edit_backend.WYSIWYG_BACKEND)
    ):
        self._request_live_wysiwyg_snapshot(
            lambda: self._open_global_search_result(
                target, query, line_number, _snapshot_ready=True
            ), purpose="開啟搜尋結果",
        )
        return
    if _snapshot_ready:
        if self._index_of_path(target) < 0:
            self._add_tab(Path(target), document_kind(Path(target)))
        self._activate_tab_after_wysiwyg_snapshot(target)
    else:
        self._open_file(target)
    if self._active_path != target or self._current_kind not in {"markdown", "text"}:
        return
    if (self._tab_state.get(target) or {}).get("pending_recovery"):
        self.statusBar().showMessage(
            "請先從「檔案 → 待復原草稿」處理這份文件的草稿。", 5000
        )
        return
    if self._edit_mode:
        if self._active_edit_backend == edit_backend.WYSIWYG_BACKEND:
            self._wysiwyg_view.focus_near_text(query)
            self.statusBar().showMessage("已在 Office 編輯器尋找搜尋文字", 3000)
            return
        self._editor_search_bar.show()
        self._set_search_escape_enabled(True)
        self._ed_find.setText(query)
        document = self._editor.document()
        block = document.findBlockByNumber(max(0, int(line_number) - 1))
        if not block.isValid():
            block = document.lastBlock()
        cursor = QTextCursor(block)
        found = document.find(query, cursor)
        if not found.isNull() and found.blockNumber() == block.blockNumber():
            cursor = found
        self._editor.setTextCursor(cursor)
        self._editor.centerCursor()
        self._editor.setFocus()
        self.statusBar().showMessage(
            f"已定位搜尋結果（來源第 {line_number} 行）", 3000
        )
        return
    self._search_bar.show()
    self._set_search_escape_enabled(True)
    changed = self._search_input.text() != query
    self._search_input.setText(query)
    if not changed:
        self._on_search_text_changed(query)
    self._renderer.find_text_after_load(query)
    reveal = getattr(self._renderer, "reveal_source_line_after_load", None)
    if callable(reveal):
        reveal(line_number)
    self._search_input.setFocus()
    self._search_input.selectAll()
    self.statusBar().showMessage(
        f"已定位搜尋區塊（來源第 {line_number} 行）", 3000
    )


def close_search(self):
    self._set_search_escape_enabled(False)
    self._search_bar.hide()
    self._search_input.clear()
    self._search_count.setText("")
    self._renderer.find_text("")
    self._pdf_view.clear_search()
    self._editor_search_bar.hide()
    current = self._stack.currentWidget()
    if current in (self._renderer, self._pdf_view):
        current.setFocus()


def on_search_text_changed(self, text: str):
    if self._current_kind == "markdown":
        self._renderer.cancel_pending_find()
    if not text:
        self._search_count.setText("")
        self._renderer.find_text("")
        self._pdf_view.clear_search()
        return

    self._search_count.setText("正在搜尋...")
    if self._current_kind == "pdf":
        self._pdf_view.search(text)
        return
    self._renderer.find_text(
        text,
        lambda found, needle=text: self._on_search_result(needle, found),
    )


def on_search_result(self, needle: str, result):
    if needle != self._search_input.text():
        return
    found = (
        result.numberOfMatches() > 0
        if hasattr(result, "numberOfMatches")
        else bool(result)
    )
    self._search_count.setText("" if found else "找不到結果")


def build_editor_search_bar(self) -> QWidget:
    bar = QWidget()
    bar.setObjectName("editorSearchBar")
    outer = QVBoxLayout(bar)
    outer.setContentsMargins(10, 6, 10, 6)
    outer.setSpacing(4)

    find_row = QHBoxLayout()
    find_row.setSpacing(4)
    self._ed_find = SearchLineEdit()
    self._ed_find.setPlaceholderText("尋找")
    self._ed_find.textChanged.connect(lambda _t: self._update_editor_match_count())
    self._ed_find.returnPressed.connect(self._editor_find_next)
    self._ed_find.previous_requested.connect(self._editor_find_prev)
    self._ed_find.cancel_requested.connect(self._close_editor_search)
    self._ed_count = QLabel("")
    self._ed_case = QCheckBox("Aa")
    self._ed_case.setToolTip("區分大小寫")
    self._ed_case.stateChanged.connect(lambda _s: self._update_editor_match_count())
    prev_btn = QPushButton("‹")
    prev_btn.setToolTip("上一個")
    prev_btn.clicked.connect(self._editor_find_prev)
    next_btn = QPushButton("›")
    next_btn.setToolTip("下一個")
    next_btn.clicked.connect(self._editor_find_next)
    close_btn = QPushButton("✕")
    close_btn.setToolTip("關閉 (Esc)")
    close_btn.clicked.connect(self._close_editor_search)
    for btn in (prev_btn, next_btn, close_btn):
        btn.setFixedWidth(34)
    find_row.addWidget(self._ed_find, 1)
    find_row.addWidget(self._ed_count)
    find_row.addWidget(self._ed_case)
    find_row.addWidget(prev_btn)
    find_row.addWidget(next_btn)
    find_row.addWidget(close_btn)

    replace_row = QHBoxLayout()
    replace_row.setSpacing(4)
    self._ed_replace = SearchLineEdit(previous_enabled=False)
    self._ed_replace.setPlaceholderText("取代為")
    self._ed_replace.returnPressed.connect(self._editor_replace_one)
    self._ed_replace.cancel_requested.connect(self._close_editor_search)
    replace_btn = QPushButton("取代")
    replace_btn.clicked.connect(self._editor_replace_one)
    replace_all_btn = QPushButton("全部取代")
    replace_all_btn.clicked.connect(self._editor_replace_all)
    replace_row.addWidget(self._ed_replace, 1)
    replace_row.addWidget(replace_btn)
    replace_row.addWidget(replace_all_btn)

    outer.addLayout(find_row)
    outer.addLayout(replace_row)
    return bar


def editor_search_style(self) -> str:
    t = self._theme
    return f"""
QWidget#editorSearchBar {{
    background: {t.window}; border-bottom: 1px solid {t.border};
}}
QWidget#editorSearchBar QLineEdit {{
    background: {t.surface}; border: 1px solid {t.border};
    border-radius: 6px; color: {t.text}; min-height: 28px; padding: 2px 8px;
}}
QWidget#editorSearchBar QLineEdit:focus {{ border-color: {t.accent}; }}
QWidget#editorSearchBar QPushButton {{
    background: {t.surface}; border: 1px solid {t.border};
    border-radius: 6px; color: {t.text}; padding: 4px 10px; min-height: 28px;
}}
QWidget#editorSearchBar QPushButton:hover {{
    background: {t.surface_hover}; border-color: {t.accent};
}}
QWidget#editorSearchBar QCheckBox {{ color: {t.text_muted}; }}
QWidget#editorSearchBar QLabel {{
    color: {t.text_muted}; font-size: 12px; padding: 0 4px;
}}
"""


def toggle_editor_search(self):
    if self._editor_search_bar.isHidden():
        selected = self._editor.textCursor().selectedText()
        if selected and " " not in selected:
            self._ed_find.setText(selected)
        self._editor_search_bar.show()
        self._set_search_escape_enabled(True)
        self._ed_find.setFocus()
        self._ed_find.selectAll()
        self._update_editor_match_count()
    else:
        self._close_editor_search()


def close_editor_search(self):
    self._set_search_escape_enabled(False)
    self._editor_search_bar.hide()
    self._editor.setFocus()


def set_search_escape_enabled(self, enabled: bool):
    """Publish a fresh token so delayed WebEngine keys cannot go stale."""
    self._search_escape_counter += 1
    generation = self._search_escape_counter if enabled else 0
    self._active_search_escape_generation = generation
    self._renderer.set_search_escape_generation(generation)
    if self._edit_preview is not None:
        self._edit_preview.set_search_escape_generation(generation)


def editor_find_flags(self):
    flags = QTextDocument.FindFlag(0)
    if self._ed_case.isChecked():
        flags |= QTextDocument.FindFlag.FindCaseSensitively
    return flags


def editor_find(self, backward: bool = False) -> bool:
    text = self._ed_find.text()
    if not text:
        self._ed_count.setText("")
        return False
    flags = self._editor_find_flags()
    if backward:
        flags |= QTextDocument.FindFlag.FindBackward
    found = self._editor.find(text, flags)
    if not found:
        cursor = self._editor.textCursor()
        cursor.movePosition(
            QTextCursor.MoveOperation.End if backward
            else QTextCursor.MoveOperation.Start
        )
        self._editor.setTextCursor(cursor)
        found = self._editor.find(text, flags)
    self._update_editor_match_count(found)
    return found


def editor_find_next(self):
    self._editor_find(False)


def editor_find_prev(self):
    self._editor_find(True)


def update_editor_match_count(self, found: bool | None = None):
    text = self._ed_find.text()
    if not text:
        self._ed_count.setText("")
        return
    doc = self._editor.toPlainText()
    if self._ed_case.isChecked():
        total = doc.count(text)
    else:
        total = doc.lower().count(text.lower())
    if total == 0:
        self._ed_count.setText("找不到")
    else:
        self._ed_count.setText(f"{total} 筆")


def editor_replace_one(self):
    find = self._ed_find.text()
    if not find:
        return
    cursor = self._editor.textCursor()
    selected = cursor.selectedText()
    case = self._ed_case.isChecked()
    matches = selected == find if case else selected.lower() == find.lower()
    if cursor.hasSelection() and matches:
        cursor.insertText(self._ed_replace.text())
    self._editor_find(False)


def editor_replace_all(self):
    find = self._ed_find.text()
    if not find:
        return
    replace = self._ed_replace.text()
    flags = self._editor_find_flags()
    doc = self._editor.document()
    edit_cursor = QTextCursor(doc)
    edit_cursor.beginEditBlock()
    count = 0
    match = doc.find(find, 0, flags)
    while not match.isNull():
        match.insertText(replace)
        count += 1
        match = doc.find(find, match.position(), flags)
    edit_cursor.endEditBlock()
    self._update_editor_match_count()
    self.statusBar().showMessage(f"已取代 {count} 筆", 2000)


def search_next(self):
    if self._current_kind == "pdf":
        self._pdf_view.search_next()
    else:
        self._renderer.find_next(self._search_input.text())


def search_prev(self):
    if self._current_kind == "pdf":
        self._pdf_view.search_prev()
    else:
        self._renderer.find_prev(self._search_input.text())


def on_pdf_search_count(self, count: int):
    if self._current_kind != "pdf":
        return
    if not self._search_input.text():
        self._search_count.setText("")
    else:
        self._search_count.setText("" if count > 0 else "找不到結果")
