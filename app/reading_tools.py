"""A contextual reading outline and portable, source-linked excerpts."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import QObject, QSettings, Qt
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .md_converter import read_text
from .navigation_history import Location, NavigationHistory
from .reading_bookmarks import (
    Bookmark,
    BookmarkStore,
    default_bookmark_name,
    is_unsafe_bookmark_path,
    new_bookmark,
)
from .reading_list import (
    ReadingListItem,
    ReadingListStore,
    default_list_title,
    is_unsafe_reading_list_path,
)
from .reading_position import remember_reading_progress
from .reading_time import estimate_reading_time, status_suffix
from .theme import collection_stylesheet
from .toc import TocView


@dataclass(frozen=True)
class Excerpt:
    identity: str
    text: str
    note: str = ""
    tags: tuple[str, ...] = ()
    page: int | None = None


def _time_suffix(text: str) -> str:
    """Keep the reading-time tail visible when the heading is elided."""
    about = text.rfind(" · 約 ")
    if about >= 0:
        return text[about:]
    for tail in (" · 不到 1 分鐘", " · 已讀完"):
        if text.endswith(tail):
            return tail
    return ""


def excerpts_markdown(path: Path, entries: list[Excerpt]) -> str:
    """Keep file URLs escaped and PDF page numbers human-readable (one based)."""
    title = path.name.replace("[", "\\[").replace("]", "\\]")
    parts = [f"# {path.stem} — 閱讀摘錄\n"]
    for entry in entries:
        fragment = (f"page={entry.page + 1}" if entry.page is not None
                    else "annotation=" + quote(entry.identity, safe=""))
        label = title + (f" · 第 {entry.page + 1} 頁" if entry.page is not None else "")
        parts.append(f"[來源：{label}](<{path.resolve().as_uri()}#{fragment}>)\n")
        if entry.text:
            parts.append("\n".join("> " + line for line in entry.text.splitlines()) + "\n")
        if entry.note:
            parts.append(entry.note + "\n")
        if entry.tags:
            parts.append("標籤：" + "、".join(entry.tags) + "\n")
    return "\n".join(parts) + "\n"


class ReadingTools(QObject):
    def __init__(self, window, settings):
        super().__init__(window)
        self.window = window
        self.settings = settings
        self.entries: list[Excerpt] = []
        self.navigation = NavigationHistory()
        self.history = self.navigation.back
        self.bookmarks = BookmarkStore(settings if isinstance(settings, QSettings) else None)
        self.reading_list = ReadingListStore(
            settings if isinstance(settings, QSettings) else None
        )
        self._replaying = False
        self._status_path = None
        self._reading_ratio = 0.0
        self._active_heading = ""
        self._theme = None
        self._estimate_key = None
        self._estimate = None
        self.status = QLabel()
        self.status.setAccessibleName("目前閱讀章節與進度")
        self.status.setMaximumWidth(520)
        window.statusBar().addPermanentWidget(self.status)
        self.dock = QDockWidget("閱讀工具", window)
        self.dock.setObjectName("readingToolsDock")
        self.tabs = QTabWidget()
        outline = QWidget()
        layout = QVBoxLayout(outline)
        row = QHBoxLayout()
        for label, callback, name in (
            ("上一章", lambda: self.step(-1), "readingPreviousHeading"),
            ("下一章", lambda: self.step(1), "readingNextHeading"),
            ("上一頁", self.go_back, "readingHistoryBack"),
            ("下一頁", self.go_forward, "readingHistoryForward"),
        ):
            button = QPushButton(label)
            button.setObjectName(name)
            button.clicked.connect(callback)
            row.addWidget(button)
            if name == "readingHistoryBack":
                self.back_button = button
            elif name == "readingHistoryForward":
                self.forward_button = button
        layout.addLayout(row)
        self.toc = TocView(self.navigate)
        layout.addWidget(self.toc)
        self.tabs.addTab(outline, "大綱")
        notes = QWidget()
        layout = QVBoxLayout(notes)
        self.query = QLineEdit()
        self.query.setPlaceholderText("篩選摘錄、筆記或標籤…")
        self.query.setAccessibleName("篩選目前文件註記")
        self.query.textChanged.connect(self.filter)
        layout.addWidget(self.query)
        self.list = QListWidget()
        self.list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.list.setWordWrap(True)
        self.list.itemActivated.connect(self.activate)
        layout.addWidget(self.list)
        self.hint = QLabel("選取後複製；未選取時複製篩選結果。雙擊回原文。")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        row = QHBoxLayout()
        copy = QPushButton("複製含來源摘錄")
        copy.clicked.connect(self.copy)
        create = QPushButton("整理成筆記")
        create.clicked.connect(self.create_note)
        row.addWidget(copy)
        row.addWidget(create)
        layout.addLayout(row)
        self.tabs.addTab(notes, "註記與摘錄")
        marks = QWidget()
        layout = QVBoxLayout(marks)
        self.bookmark_list = QListWidget()
        self.bookmark_list.setObjectName("readingBookmarkList")
        self.bookmark_list.setWordWrap(True)
        self.bookmark_list.itemActivated.connect(self._activate_bookmark)
        layout.addWidget(self.bookmark_list)
        mark_row = QHBoxLayout()
        add_mark = QPushButton("新增書籤")
        add_mark.setObjectName("readingBookmarkAdd")
        add_mark.clicked.connect(lambda: self.add_bookmark())
        rename_mark = QPushButton("重新命名")
        rename_mark.setObjectName("readingBookmarkRename")
        rename_mark.clicked.connect(self._rename_selected_bookmark)
        delete_mark = QPushButton("刪除")
        delete_mark.setObjectName("readingBookmarkDelete")
        delete_mark.clicked.connect(self._delete_selected_bookmark)
        mark_row.addWidget(add_mark)
        mark_row.addWidget(rename_mark)
        mark_row.addWidget(delete_mark)
        layout.addLayout(mark_row)
        self.tabs.addTab(marks, "書籤")
        queue = QWidget()
        layout = QVBoxLayout(queue)
        self.reading_list_widget = QListWidget()
        self.reading_list_widget.setObjectName("readingListWidget")
        self.reading_list_widget.setWordWrap(True)
        self.reading_list_widget.itemActivated.connect(self._activate_reading_list_item)
        layout.addWidget(self.reading_list_widget)
        list_row = QHBoxLayout()
        add_item = QPushButton("加入待讀")
        add_item.setObjectName("readingListAdd")
        add_item.clicked.connect(lambda: self.add_to_reading_list())
        toggle_item = QPushButton("切換已讀")
        toggle_item.setObjectName("readingListToggle")
        toggle_item.clicked.connect(self._toggle_selected_reading_list_item)
        remove_item = QPushButton("移除")
        remove_item.setObjectName("readingListRemove")
        remove_item.clicked.connect(self._remove_selected_reading_list_item)
        list_row.addWidget(add_item)
        list_row.addWidget(toggle_item)
        list_row.addWidget(remove_item)
        layout.addLayout(list_row)
        self.tabs.addTab(queue, "閱讀清單")
        self._show_bookmarks()
        self._show_reading_list()
        self._sync_history_actions()
        container = QWidget()
        outer = QVBoxLayout(container)
        outer.setContentsMargins(4, 4, 4, 4)
        controls = QHBoxLayout()
        controls.addStretch()
        self.pin = QPushButton("釘選面板")
        self.pin.setCheckable(True)
        self.pin.setAccessibleName("固定右側工具面板位置")
        self.pin.setToolTip("固定閱讀工具與屬性面板，避免拖動或浮出視窗；仍可關閉面板。")
        controls.addWidget(self.pin)
        outer.addLayout(controls)
        outer.addWidget(self.tabs)
        self.dock.setWidget(container)
        window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        window.tabifyDockWidget(window._properties_dock, self.dock)
        self.dock.hide()
        pinned = settings.value("reading_tools_pinned", False)
        self.pin.setChecked(pinned is True or str(pinned).lower() in {"1", "true"})
        self._apply_pinned(self.pin.isChecked(), persist=False)
        self.pin.toggled.connect(self._apply_pinned)
        self.dock.visibilityChanged.connect(lambda visible: self.refresh() if visible else None)
        changed = getattr(window._panel.toc, "entries_changed", None)
        if hasattr(changed, "connect"):
            changed.connect(self.update_outline)
        window._renderer.active_anchor_changed.connect(self.toc.set_active_anchor)
        window._renderer.active_anchor_changed.connect(self._heading_changed)
        progress = getattr(window._renderer, "reading_progress_changed", None)
        if hasattr(progress, "connect"):
            progress.connect(self._progress_changed)
        window._pdf_view.page_changed.connect(self._page_changed)
        window._view_menu.addAction(self.dock.toggleViewAction())

    def _apply_pinned(self, pinned, *, persist=True):
        features = QDockWidget.DockWidgetFeature.DockWidgetClosable
        if not pinned:
            features |= (QDockWidget.DockWidgetFeature.DockWidgetMovable
                         | QDockWidget.DockWidgetFeature.DockWidgetFloatable)
        for dock in (self.dock, self.window._properties_dock):
            if pinned and dock.isFloating():
                dock.setFloating(False)
            dock.setFeatures(features)
        self.pin.setText("已釘選面板" if pinned else "釘選面板")
        if persist:
            self.settings.setValue("reading_tools_pinned", bool(pinned))

    def _heading_changed(self, anchor):
        self.sync_status()
        self._active_heading = next((str(title) for _level, title, target in
                                     self.window._panel.toc.entries() if target == anchor), "")
        self.sync_status()

    def _progress_changed(self, ratio):
        self.sync_status()
        self._reading_ratio = max(0.0, min(1.0, float(ratio)))
        path = self.window._current_file
        if path and not is_unsafe_reading_list_path(str(path)):
            remember_reading_progress(
                str(path),
                self._reading_ratio,
                self.settings if isinstance(self.settings, QSettings) else None,
            )
            if self.reading_list.get(str(path)) is not None:
                self._show_reading_list()
        self.sync_status()

    def sync_status(self):
        window = self.window
        self.apply_theme(window._theme)
        if window._current_file != self._status_path:
            self._status_path = window._current_file
            self._reading_ratio = 0.0
            self._active_heading = ""
        visible = bool(window._current_file and window._current_kind in {"markdown", "pdf"}
                       and not window._edit_mode)
        self.status.setVisible(visible)
        if not visible:
            return
        if window._current_kind == "pdf":
            total = window._pdf_view.page_count()
            text = (f"第 {window._pdf_view.current_page() + 1} / {total} 頁"
                    if total else "正在取得頁碼…")
        else:
            base = f"閱讀 {self._reading_ratio:.0%}"
            if self._active_heading:
                base += " · " + self._active_heading
            text = base + self._reading_time_suffix()
        self.status.setToolTip(text)
        self.status.setAccessibleName(text)
        self.status.setText(self._fit_status_text(text))

    def apply_theme(self, theme):
        if self._theme == theme:
            return
        self._theme = theme
        self.tabs.setStyleSheet(f"""
QTabWidget::pane {{ background: {theme.surface}; border: 1px solid {theme.border}; }}
QTabWidget > QWidget {{ background: {theme.surface}; color: {theme.text}; }}
QTabBar::tab {{ background: {theme.window}; color: {theme.text_muted}; padding: 8px 10px; }}
QTabBar::tab:selected {{ background: {theme.surface}; color: {theme.text};
    border-bottom: 2px solid {theme.accent}; }}
QLabel {{ color: {theme.text_muted}; background: transparent; }}
QLineEdit {{ background: {theme.window}; color: {theme.text}; border: 1px solid {theme.border};
    padding: 7px; border-radius: 4px; }}
QLineEdit:focus {{ border: 2px solid {theme.accent}; }}
""")
        self.list.setStyleSheet(collection_stylesheet(theme, "QListWidget"))
        self.bookmark_list.setStyleSheet(collection_stylesheet(theme, "QListWidget"))
        self.reading_list_widget.setStyleSheet(collection_stylesheet(theme, "QListWidget"))
        self.toc.apply_theme(theme)

    def update_outline(self, entries):
        if self.dock.isHidden():
            return
        if self.toc.entries() == list(entries):
            return
        self.toc._populate(entries, "目前文件沒有大綱")

    def _page_changed(self, page):
        self.sync_status()
        candidates = [target for target in self.toc._anchors
                      if isinstance(target, int) and target <= page]
        self.toc.set_active_anchor(max(candidates) if candidates else None)

    def refresh(self):
        self.sync_status()
        self._sync_history_actions()
        if self.dock.isHidden():
            return
        self.update_outline(self.window._panel.toc.entries() or [])
        if self.toc._theme != self.window._theme:
            self.toc.apply_theme(self.window._theme)
        self.entries = []
        if self.window._current_kind == "markdown":
            self.entries = [Excerpt(a.id, a.exact, a.note, tuple(a.tags))
                            for a in self.window._doc_annotations.annotations]
        elif self.window._current_kind == "pdf":
            self.entries = [Excerpt(a.id, a.text, a.note, tuple(a.tags), a.page)
                            for a in getattr(self.window, "_pdf_highlights", [])]
            self.entries += [Excerpt(a.id, "", a.note, tuple(a.tags), a.page)
                             for a in getattr(self.window, "_pdf_notes", [])]
        self.filter()
        self._show_reading_list()

    def filter(self, *_args):
        terms = self.query.text().casefold().split()
        self.list.clear()
        for entry in self.entries:
            text = "\n".join(filter(None, (entry.text, entry.note, " · ".join(entry.tags))))
            if not all(term in text.casefold() for term in terms):
                continue
            prefix = f"第 {entry.page + 1} 頁 · " if entry.page is not None else ""
            if (getattr(self.window, "_annotation_orphans_path", None) == self.window._current_file
                    and entry.identity in getattr(self.window, "_annotation_orphans", set())):
                prefix += "找不到原文 · "
            item = QListWidgetItem(prefix + text)
            item.setData(Qt.ItemDataRole.UserRole, entry)
            self.list.addItem(item)
        self.hint.setText(f"{self.list.count()} 則 · 雙擊回原文；未選取時匯出全部篩選結果。")

    def selected_entries(self):
        items = self.list.selectedItems() or [self.list.item(i) for i in range(self.list.count())]
        return [item.data(Qt.ItemDataRole.UserRole) for item in items]

    def copy(self):
        if self.window._current_file and self.selected_entries():
            QApplication.clipboard().setText(excerpts_markdown(
                self.window._current_file, self.selected_entries()))
            self.window.statusBar().showMessage("已複製摘錄及來源連結。", 4000)

    def create_note(self):
        if self.window._current_file and self.selected_entries():
            self.window._new_draft(excerpts_markdown(
                self.window._current_file, self.selected_entries()))

    def current_location(self) -> Location | None:
        window = self.window
        path = window._current_file
        if not path:
            return None
        kind = window._current_kind or "markdown"
        if kind == "pdf":
            return Location(str(path), "pdf", int(window._pdf_view.current_page()))
        reader = getattr(window._renderer, "scroll_y", None)
        if callable(reader):
            scroll = int(reader() or 0)
        else:
            scroll = int(getattr(window._renderer, "_scroll_y", 0) or 0)
        anchor = str(getattr(window._renderer, "_current_anchor", "") or "")
        return Location(str(path), kind, max(0, scroll), anchor)

    def note_departure(self) -> None:
        if self._replaying:
            return
        self.navigation.record(self.current_location())
        self._sync_history_actions()

    def remember(self):
        self.note_departure()

    def navigate(self, target):
        self.remember()
        self.window._scroll_to_anchor(target)

    def step(self, direction):
        self.refresh()
        self.toc.step(direction)

    def go_back(self):
        target = self.navigation.retreat(self.current_location())
        self._sync_history_actions()
        if target is not None:
            self._open_location(target)

    def go_forward(self):
        target = self.navigation.advance(self.current_location())
        self._sync_history_actions()
        if target is not None:
            self._open_location(target)

    def add_bookmark(self, name: str | None = None) -> Bookmark | None:
        location = self.current_location()
        if location is None:
            self.window.statusBar().showMessage("請先開啟文件再加入書籤。", 4000)
            return None
        if is_unsafe_bookmark_path(location.path):
            self._refuse_remote_bookmark("無法為網路或裝置路徑加入書籤。")
            return None
        chosen = name
        if chosen is None:
            chosen = self._ask_name("新增書籤", self._default_bookmark_name())
        if chosen is None:
            return None
        renderer = self.window._renderer
        anchor = getattr(renderer, "_scroll_anchor", None)
        signature = getattr(renderer, "_document_signature", None)
        mark = new_bookmark(
            path=location.path,
            kind=location.kind if location.kind in {"markdown", "pdf", "text"} else "markdown",
            name=chosen,
            scroll_y=0 if location.kind == "pdf" else location.position,
            page=location.position if location.kind == "pdf" else 0,
            anchor=anchor if isinstance(anchor, dict) else None,
            signature=signature if isinstance(signature, tuple) else None,
            heading=self._active_heading,
        )
        stored = self.bookmarks.add(mark) if mark is not None else None
        if stored is None:
            self.window.statusBar().showMessage("無法加入書籤。", 4000)
            return None
        self._show_bookmarks()
        self.window.statusBar().showMessage(f"已加入書籤「{stored.name}」。", 4000)
        return stored

    def rename_bookmark(self, bookmark_id: str, name: str | None = None) -> bool:
        current = self.bookmarks.get(bookmark_id)
        if current is None:
            return False
        chosen = name if name is not None else self._ask_name("重新命名書籤", current.name)
        if chosen is None:
            return False
        updated = self.bookmarks.rename(bookmark_id, chosen)
        self._show_bookmarks()
        return updated is not None

    def delete_bookmark(self, bookmark_id: str) -> bool:
        removed = self.bookmarks.delete(bookmark_id)
        if removed:
            self._show_bookmarks()
        return removed

    def jump_to_bookmark(self, mark: Bookmark) -> None:
        path = mark.path if isinstance(mark.path, str) else ""
        if is_unsafe_bookmark_path(path):
            self._refuse_remote_bookmark()
            return
        self.note_departure()
        window = self.window
        if mark.kind != "pdf":
            state = getattr(window, "_tab_state", {}).get(str(Path(mark.path)))
            if isinstance(state, dict):
                state["scroll"] = mark.scroll_y
            renderer = window._renderer
            if hasattr(renderer, "arm_reading_restore"):
                renderer.arm_reading_restore(
                    mark.scroll_y, mark.anchor(), mark.signature or None
                )
        position = mark.page if mark.kind == "pdf" else mark.scroll_y
        opener = getattr(window, "_open_reading_bookmark", None)
        if callable(opener):
            opener(path, mark.kind, position)
            return
        self._open_location(Location(path, mark.kind, position))

    def _refuse_remote_bookmark(self, message: str = "無法開啟網路或裝置路徑。") -> None:
        bar = getattr(self.window, "statusBar", None)
        if callable(bar):
            bar().showMessage(message, 4000)

    @property
    def replaying(self) -> bool:
        return self._replaying

    def _open_location(self, location: Location) -> None:
        # Plain text has no preview scroll target. Opening the file is enough
        # and must not ask the editor to leave its document for a preview.
        if location.kind == "text":
            self._replaying = True
            try:
                self.window._open_file(location.path)
            finally:
                self._replaying = False
            return
        fragment = (
            f"page={location.position + 1}" if location.kind == "pdf"
            else f"scroll={max(0, location.position)}"
        )
        self._replaying = True
        try:
            self.window._open_document_target(location.path, fragment)
        finally:
            self._replaying = False

    def _sync_history_actions(self) -> None:
        back = self.navigation.can_back()
        forward = self.navigation.can_forward()
        self.back_button.setEnabled(back)
        self.forward_button.setEnabled(forward)
        for name, enabled in (
            ("_reading_back_action", back),
            ("_reading_forward_action", forward),
        ):
            action = getattr(self.window, name, None)
            if action is not None:
                action.setEnabled(enabled)

    def _reading_time_suffix(self) -> str:
        if self.window._current_kind != "markdown":
            return ""
        estimate = self._cached_estimate()
        if estimate is None:
            return ""
        return status_suffix(estimate, self._reading_ratio)

    def _cached_estimate(self):
        text, key = self._markdown_source()
        if text is None:
            self._estimate_key = None
            self._estimate = None
            return None
        if key == self._estimate_key and self._estimate is not None:
            return self._estimate
        self._estimate_key = key
        self._estimate = estimate_reading_time(text)
        return self._estimate

    def _markdown_source(self) -> tuple[str | None, tuple]:
        """Read the open Markdown buffer when it exists, otherwise the file."""
        window = self.window
        path = window._current_file
        if path is None:
            return None, ()
        tab_state = getattr(window, "_tab_state", None)
        state = tab_state.get(str(path), {}) if isinstance(tab_state, dict) else {}
        document = state.get("editor_document") if isinstance(state, dict) else None
        if document is not None and hasattr(document, "toPlainText"):
            try:
                text = document.toPlainText()
            except RuntimeError:
                text = None
            if isinstance(text, str):
                revision = document.revision() if hasattr(document, "revision") else 0
                return text, ("doc", str(path), revision)
        try:
            stat = Path(path).stat()
        except OSError:
            return None, ()
        loaded = read_text(Path(path))
        if loaded is None:
            return None, ()
        return loaded[0], ("file", str(path), stat.st_mtime_ns, stat.st_size)

    def _fit_status_text(self, text: str) -> str:
        metrics = self.status.fontMetrics()
        width = 500
        if metrics.horizontalAdvance(text) <= width:
            return text
        suffix = _time_suffix(text)
        if not suffix:
            return metrics.elidedText(text, Qt.TextElideMode.ElideRight, width)
        base = text[: -len(suffix)]
        budget = max(80, width - metrics.horizontalAdvance(suffix))
        shortened = metrics.elidedText(base, Qt.TextElideMode.ElideRight, budget)
        return shortened + suffix

    def _default_bookmark_name(self) -> str:
        path = self.window._current_file
        return default_bookmark_name(self._active_heading, str(path) if path else "")

    def _ask_name(self, title: str, initial: str) -> str | None:
        text, ok = QInputDialog.getText(self.dock, title, "名稱", text=initial)
        if not ok:
            return None
        cleaned = " ".join(text.split())
        return cleaned or None

    def _show_bookmarks(self) -> None:
        selected = self.bookmark_list.currentItem()
        selected_id = None
        if selected is not None:
            mark = selected.data(Qt.ItemDataRole.UserRole)
            selected_id = getattr(mark, "id", None)
        self.bookmark_list.clear()
        restore = None
        for mark in self.bookmarks.items:
            label = f"{mark.name} — {Path(mark.path).name}"
            item = QListWidgetItem(label)
            item.setToolTip(f"{mark.name}\n{mark.path}")
            item.setData(Qt.ItemDataRole.UserRole, mark)
            self.bookmark_list.addItem(item)
            if mark.id == selected_id:
                restore = item
        if restore is not None:
            self.bookmark_list.setCurrentItem(restore)

    def _selected_bookmark(self) -> Bookmark | None:
        item = self.bookmark_list.currentItem()
        mark = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        return mark if isinstance(mark, Bookmark) else None

    def _activate_bookmark(self, item) -> None:
        mark = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(mark, Bookmark):
            self.jump_to_bookmark(mark)

    def _rename_selected_bookmark(self) -> None:
        mark = self._selected_bookmark()
        if mark is None:
            self.window.statusBar().showMessage("請先選取要重新命名的書籤。", 4000)
            return
        self.rename_bookmark(mark.id)

    def _delete_selected_bookmark(self) -> None:
        mark = self._selected_bookmark()
        if mark is None:
            self.window.statusBar().showMessage("請先選取要刪除的書籤。", 4000)
            return
        self.delete_bookmark(mark.id)

    def add_to_reading_list(self, path: str | None = None) -> ReadingListItem | None:
        target = path or (str(self.window._current_file) if self.window._current_file else "")
        if not target:
            self.window.statusBar().showMessage("請先開啟文件再加入閱讀清單。", 4000)
            return None
        if is_unsafe_reading_list_path(target):
            self._refuse_remote_bookmark("無法把網路或裝置路徑加入閱讀清單。")
            return None
        stored = self.reading_list.add(target, title=default_list_title(target))
        if stored is None:
            self.window.statusBar().showMessage("無法加入閱讀清單。", 4000)
            return None
        self._show_reading_list()
        self.window.statusBar().showMessage(f"已加入待讀「{stored.title}」。", 4000)
        return stored

    def toggle_reading_list_item(self, path: str | None = None) -> ReadingListItem | None:
        target = path or self._selected_reading_list_path()
        if not target:
            current = self.window._current_file
            target = str(current) if current else ""
        if not target:
            self.window.statusBar().showMessage("請先選取閱讀清單項目。", 4000)
            return None
        if is_unsafe_reading_list_path(target):
            self._refuse_remote_bookmark("無法更新網路或裝置路徑。")
            return None
        if self.reading_list.get(target) is None:
            added = self.add_to_reading_list(target)
            if added is None:
                return None
        updated = self.reading_list.toggle_status(target)
        self._show_reading_list()
        return updated

    def remove_reading_list_item(self, path: str | None = None) -> bool:
        target = path or self._selected_reading_list_path()
        if not target:
            current = self.window._current_file
            target = str(current) if current else ""
        if not target:
            self.window.statusBar().showMessage("請先選取要移除的清單項目。", 4000)
            return False
        if is_unsafe_reading_list_path(target):
            self._refuse_remote_bookmark("無法移除網路或裝置路徑。")
            return False
        removed = self.reading_list.remove(target)
        self._show_reading_list()
        return removed

    def open_reading_list_item(self, item: ReadingListItem) -> None:
        path = item.path if isinstance(item.path, str) else ""
        if is_unsafe_reading_list_path(path):
            self._refuse_remote_bookmark()
            return
        self.note_departure()
        opener = getattr(self.window, "_open_reading_list_item", None)
        if callable(opener):
            opener(path)
            return
        self.window._open_file(path)

    def _show_reading_list(self) -> None:
        selected = self.reading_list_widget.currentItem()
        selected_path = None
        if selected is not None:
            current = selected.data(Qt.ItemDataRole.UserRole)
            selected_path = getattr(current, "path", None)
        self.reading_list_widget.clear()
        restore = None
        live_path = str(self.window._current_file) if self.window._current_file else ""
        settings = self.settings if isinstance(self.settings, QSettings) else None
        for entry in self.reading_list.items:
            live = self._reading_ratio if entry.path == live_path else None
            percent = self.reading_list.progress_percent(
                entry.path, live_ratio=live, settings=settings
            )
            row = QListWidgetItem(entry.label(percent))
            row.setToolTip(f"{entry.title}\n{entry.path}\n已讀 {percent}%")
            row.setData(Qt.ItemDataRole.UserRole, entry)
            self.reading_list_widget.addItem(row)
            if entry.path == selected_path:
                restore = row
        if restore is not None:
            self.reading_list_widget.setCurrentItem(restore)

    def _selected_reading_list_path(self) -> str:
        item = self.reading_list_widget.currentItem()
        entry = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        return entry.path if isinstance(entry, ReadingListItem) else ""

    def _activate_reading_list_item(self, item) -> None:
        entry = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(entry, ReadingListItem):
            self.open_reading_list_item(entry)

    def _toggle_selected_reading_list_item(self) -> None:
        self.toggle_reading_list_item()

    def _remove_selected_reading_list_item(self) -> None:
        self.remove_reading_list_item()

    def activate(self, item):
        entry = item.data(Qt.ItemDataRole.UserRole)
        self.remember()
        if entry.page is not None:
            self.window._pdf_view.jump_to_page(entry.page)
        elif self.window._find_annotation(entry.identity) is not None:
            self.window._annot_activated(entry.identity)
        else:
            self.window.statusBar().showMessage("來源註記已不存在，請重新整理。", 5000)
