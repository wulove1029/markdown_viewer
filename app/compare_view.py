"""Read-only split compare pane for a second document beside the main view.

The right-hand ``ComparePane`` never creates a writable ``QTextDocument``,
never writes to disk, and never mutates ``MainWindow._tab_state``. Secondary
``RendererView`` / ``PdfView`` instances are created only when the user opens
the pane and are released when it closes.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QKeySequence, QShortcut, QTextDocument
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .document_tabs import tab_path_key
from .file_types import document_kind, is_supported_document
from .md_converter import read_text_detailed
from .portal_refs import (
    PortalStore,
    PortalTarget,
    choose_portal_target,
    is_unsafe_portal_path,
    load_portal_mode,
    new_binding,
    save_portal_mode,
)
from .web_security import document_host

UNSAVED_BADGE = "未儲存內容"
DEBOUNCE_MS = 300
SYNC_SCROLL_INTERVAL_MS = 120
PORTAL_INTERVAL_MS = 180
LIBRARY_FILE_LIMIT = 8000
LIBRARY_CACHE_TTL_S = 2.0
_SELECT_FILE_LABEL = "選擇檔案…"
_EMPTY_TITLE = "尚未選擇對照文件"


def create_renderer_view():
    """Factory so tests can substitute a fake renderer without WebEngine."""
    from .renderer import RendererView

    return RendererView()


def create_pdf_view():
    """Factory so tests can substitute a fake PDF view."""
    from .pdf_view import PdfView

    return PdfView()


def is_unsafe_compare_path(path: str | Path | None) -> bool:
    """Reject UNC, device-namespace, and empty targets before any disk I/O."""
    if path is None:
        return True
    text = str(path).strip()
    if not text:
        return True
    normalized = text.replace("/", "\\")
    if normalized.startswith("\\\\") or text.startswith("//"):
        return True
    if document_host(text):
        return True
    return False


def compare_path_error(
    path: str | Path | None, *, allow_missing: bool = False
) -> str | None:
    """Return a user-facing status when *path* cannot be compared."""
    if is_unsafe_compare_path(path):
        return "無法開啟網路或裝置路徑。"
    target = Path(str(path))
    kind = document_kind(target)
    if not kind or not is_supported_document(target):
        return "不支援這種檔案格式。"
    try:
        exists = target.is_file()
    except OSError:
        return "無法讀取這個路徑。"
    if not exists and not allow_missing:
        return "找不到要對照的檔案。"
    return None


def find_open_tab_key(window, path: str | Path | None) -> str | None:
    """Return the tab-bar key for *path* when that document is already open."""
    if path is None:
        return None
    try:
        wanted = tab_path_key(path)
    except (OSError, RuntimeError, ValueError):
        wanted = os.path.normcase(str(path))
    tab_bar = getattr(window, "_tab_bar", None)
    if tab_bar is None:
        return None
    for index in range(tab_bar.count()):
        key = tab_bar.tabData(index)
        if not isinstance(key, str) or not key:
            continue
        try:
            if tab_path_key(key) == wanted:
                return key
        except (OSError, RuntimeError, ValueError):
            if os.path.normcase(key) == os.path.normcase(str(path)):
                return key
    return None


def live_editor_document(window, tab_key: str | None) -> QTextDocument | None:
    """Read the tab's existing editor document; never allocate a new one."""
    if not tab_key:
        return None
    active = getattr(window, "_active_path", None)
    editor = getattr(window, "_editor", None)
    if (
        active == tab_key
        and getattr(window, "_edit_mode", False)
        and editor is not None
    ):
        document = editor.document()
        if isinstance(document, QTextDocument):
            return document
    state = (getattr(window, "_tab_state", None) or {}).get(tab_key) or {}
    document = state.get("editor_document")
    if isinstance(document, QTextDocument):
        return document
    return None


def snapshot_tab_state(window) -> dict:
    """Copy tab-state identity so tests can prove compare never mutates it."""
    state = getattr(window, "_tab_state", {}) or {}
    snapshot = {}
    for key, value in state.items():
        snapshot[key] = {
            "keys": tuple(sorted(value.keys())) if isinstance(value, dict) else (),
            "document": value.get("editor_document") if isinstance(value, dict) else None,
            "modified": (
                value["editor_document"].isModified()
                if isinstance(value, dict)
                and isinstance(value.get("editor_document"), QTextDocument)
                else None
            ),
        }
    return snapshot


class ComparePane(QWidget):
    """Header plus a strictly read-only view of one comparison document."""

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self._window = window
        self.setObjectName("comparePane")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._path: str | None = None
        self._kind = ""
        self._unsaved = False
        self._sync_scroll = False
        self._portal_mode = False
        self._portal_store = PortalStore(_window_settings(window))
        self._last_portal_target: PortalTarget | None = None
        self._library_file_cache: dict[str, object] = {}
        self._watched_document: QTextDocument | None = None
        self._renderer = None
        self._pdf_view = None
        self._text_view: QPlainTextEdit | None = None
        self._status_message = ""
        self._applying_selector = False

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(DEBOUNCE_MS)
        self._debounce.timeout.connect(self.refresh_from_source)

        self._sync_timer = QTimer(self)
        self._sync_timer.setInterval(SYNC_SCROLL_INTERVAL_MS)
        self._sync_timer.timeout.connect(self._sync_scroll_from_primary)

        self._portal_timer = QTimer(self)
        self._portal_timer.setInterval(PORTAL_INTERVAL_MS)
        self._portal_timer.timeout.connect(self._portal_tick)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QWidget(self)
        header.setObjectName("compareHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(8, 4, 8, 4)
        header_layout.setSpacing(6)

        from .i18n import t

        self.setAccessibleName(t("a11y.compare.pane"))
        self._selector = QComboBox(header)
        self._selector.setObjectName("compareDocumentSelector")
        self._selector.setAccessibleName(t("a11y.compare.selector"))
        self._selector.setMinimumWidth(140)
        self._selector.currentIndexChanged.connect(self._on_selector_changed)
        header_layout.addWidget(self._selector, stretch=1)

        self._title = QLabel(_EMPTY_TITLE, header)
        self._title.setObjectName("compareTitleLabel")
        header_layout.addWidget(self._title)

        self._badge = QLabel(UNSAVED_BADGE, header)
        self._badge.setObjectName("compareUnsavedBadge")
        self._badge.hide()
        header_layout.addWidget(self._badge)

        self._sync_button = QToolButton(header)
        self._sync_button.setObjectName("compareSyncScrollButton")
        self._sync_button.setText("同步捲動")
        self._sync_button.setCheckable(True)
        self._sync_button.setChecked(False)
        self._sync_button.setToolTip("同步捲動（預設關閉）")
        self._sync_button.setAccessibleName(t("a11y.compare.sync"))
        self._sync_button.toggled.connect(self._on_sync_toggled)
        header_layout.addWidget(self._sync_button)

        self._portal_button = QToolButton(header)
        self._portal_button.setObjectName("comparePortalButton")
        self._portal_button.setText("自動參照")
        self._portal_button.setCheckable(True)
        self._portal_button.setChecked(False)
        self._portal_button.setToolTip("自動參照（Portal）：捲過已綁定區段或文內參照時跳轉對照位置")
        self._portal_button.setAccessibleName(t("a11y.compare.portal"))
        self._portal_button.toggled.connect(self._on_portal_toggled)
        header_layout.addWidget(self._portal_button)

        self._bind_button = QToolButton(header)
        self._bind_button.setObjectName("comparePortalBindButton")
        self._bind_button.setText("綁定")
        self._bind_button.setToolTip("把主視窗目前章節綁到對照窗格位置")
        self._bind_button.setAccessibleName(t("a11y.compare.bind"))
        self._bind_button.clicked.connect(self.bind_current_portal)
        header_layout.addWidget(self._bind_button)

        self._unbind_button = QToolButton(header)
        self._unbind_button.setObjectName("comparePortalUnbindButton")
        self._unbind_button.setText("解除")
        self._unbind_button.setToolTip("解除選取的參照綁定")
        self._unbind_button.clicked.connect(self.unbind_selected_portal)
        header_layout.addWidget(self._unbind_button)

        self._close_button = QToolButton(header)
        self._close_button.setObjectName("compareCloseButton")
        self._close_button.setText("關閉")
        self._close_button.setToolTip("關閉右側對照視窗 (Esc)")
        self._close_button.setAccessibleName(t("a11y.compare.close"))
        self._close_button.clicked.connect(self._request_close)
        header_layout.addWidget(self._close_button)

        layout.addWidget(header)

        self._portal_list = QListWidget(self)
        self._portal_list.setObjectName("comparePortalList")
        self._portal_list.setMaximumHeight(72)
        self._portal_list.hide()
        layout.addWidget(self._portal_list)

        self._status = QLabel("", self)
        self._status.setObjectName("compareStatusLabel")
        self._status.setWordWrap(True)
        self._status.hide()
        layout.addWidget(self._status)

        self._stack = QStackedWidget(self)
        self._placeholder = QLabel("選擇要對照的文件", self)
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._stack.addWidget(self._placeholder)
        layout.addWidget(self._stack, stretch=1)

        self._escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._escape.activated.connect(self._request_close)

        self.refresh_theme()
        self.reload_selector()
        self.set_portal_mode(load_portal_mode(_window_settings(window)), persist=False)

    @property
    def path(self) -> str | None:
        return self._path

    @property
    def unsaved(self) -> bool:
        return self._unsaved

    @property
    def sync_scroll_enabled(self) -> bool:
        return self._sync_scroll

    @property
    def portal_mode_enabled(self) -> bool:
        return self._portal_mode

    @property
    def last_portal_target(self) -> PortalTarget | None:
        return self._last_portal_target

    @property
    def renderer_view(self):
        return self._renderer

    @property
    def pdf_view(self):
        return self._pdf_view

    @property
    def status_message(self) -> str:
        return self._status_message

    def has_secondary_view(self) -> bool:
        return self._renderer is not None or self._pdf_view is not None

    def refresh_theme(self) -> None:
        theme = getattr(self._window, "_theme", None)
        accent = getattr(theme, "accent", "#456b9e")
        surface = getattr(theme, "surface", "#ffffff")
        text = getattr(theme, "text", "#1f2933")
        muted = getattr(theme, "text_muted", "#667085")
        border = getattr(theme, "border", "#d0d5dd")
        warning = getattr(theme, "warning", "#b54708")
        self.setStyleSheet(
            f"""
            QWidget#comparePane {{
                background: {surface};
                color: {text};
            }}
            QWidget#compareHeader {{
                background: {surface};
                border-bottom: 1px solid {border};
            }}
            QLabel#compareUnsavedBadge {{
                color: {warning};
                border: 1px solid {warning};
                border-radius: 4px;
                padding: 1px 6px;
            }}
            QLabel#compareStatusLabel {{
                color: {muted};
                padding: 8px 12px;
            }}
            """
        )
        self._accent = accent
        self._base_stylesheet = self.styleSheet()
        self.set_active_indicator(self.hasFocus() or self._contains_focus())

    def set_active_indicator(self, active: bool) -> None:
        accent = getattr(self, "_accent", "#456b9e")
        base = getattr(self, "_base_stylesheet", self.styleSheet())
        border = accent if active else "transparent"
        self.setStyleSheet(
            base + f"\nQWidget#comparePane {{ border: 2px solid {border}; }}\n"
        )

    def reload_selector(self) -> None:
        self._applying_selector = True
        current = self._path
        self._selector.clear()
        tab_bar = getattr(self._window, "_tab_bar", None)
        if tab_bar is not None:
            for index in range(tab_bar.count()):
                key = tab_bar.tabData(index)
                if isinstance(key, str) and key:
                    self._selector.addItem(Path(key).name, key)
        if current and self._selector.findData(current) < 0:
            self._selector.addItem(Path(current).name, current)
        self._selector.addItem(_SELECT_FILE_LABEL, "")
        if current:
            found = self._selector.findData(current)
            if found >= 0:
                self._selector.setCurrentIndex(found)
        self._applying_selector = False

    def open_path(self, path: str | Path | None) -> bool:
        if path is None:
            self._show_status("請先開啟要對照的文件。")
            return False
        tab_key = find_open_tab_key(self._window, path)
        allow_missing = tab_key is not None
        error = compare_path_error(path, allow_missing=allow_missing)
        if error:
            self._path = str(path)
            self._kind = document_kind(path)
            self._set_header(Path(str(path)).name, unsaved=False)
            self._show_status(error)
            self._notify_status(error)
            self.reload_selector()
            return False
        self._path = tab_key or str(Path(path))
        self._kind = document_kind(self._path)
        self.reload_selector()
        self.refresh_from_source()
        return True

    def refresh_from_source(self) -> None:
        if not self._path:
            return
        tab_key = find_open_tab_key(self._window, self._path)
        document = live_editor_document(self._window, tab_key)
        self._watch_document(document)
        kind = document_kind(self._path) or self._kind
        self._kind = kind
        title = Path(self._path).name

        if kind == "pdf":
            self._unsaved = False
            self._set_header(title, unsaved=False)
            self._show_pdf(self._path)
            return

        text = None
        unsaved = False
        if document is not None:
            text = document.toPlainText()
            unsaved = bool(document.isModified())
        else:
            error = compare_path_error(self._path, allow_missing=False)
            if error:
                self._set_header(title, unsaved=False)
                self._show_status(error)
                self._notify_status(error)
                return
            try:
                loaded = read_text_detailed(Path(self._path))
            except OSError:
                loaded = None
            if loaded is None:
                message = "無法讀取這個檔案。"
                self._set_header(title, unsaved=False)
                self._show_status(message)
                self._notify_status(message)
                return
            text = loaded[0]

        self._unsaved = unsaved
        self._set_header(title, unsaved=unsaved)
        self._clear_status()
        if kind == "text":
            self._show_text(text or "")
        else:
            self._show_markdown(text or "", self._path)

    def release_views(self) -> None:
        self._debounce.stop()
        self._sync_timer.stop()
        self._portal_timer.stop()
        self._watch_document(None)
        if self._renderer is not None:
            deactivate = getattr(self._renderer, "deactivate", None)
            if callable(deactivate):
                deactivate()
            self._stack.removeWidget(self._renderer)
            self._renderer.setParent(None)
            self._renderer.deleteLater()
            self._renderer = None
        if self._pdf_view is not None:
            self._stack.removeWidget(self._pdf_view)
            self._pdf_view.setParent(None)
            self._pdf_view.deleteLater()
            self._pdf_view = None
        if self._text_view is not None:
            self._stack.removeWidget(self._text_view)
            self._text_view.setParent(None)
            self._text_view.deleteLater()
            self._text_view = None
        self._stack.setCurrentWidget(self._placeholder)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._request_close()
            event.accept()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        update_focus_indicators(self._window)

    def _contains_focus(self) -> bool:
        focused = QApplication.focusWidget()
        return focused is not None and (focused is self or self.isAncestorOf(focused))

    def _request_close(self) -> None:
        close_compare_pane(self._window)

    def _on_selector_changed(self, _index: int) -> None:
        if self._applying_selector:
            return
        data = self._selector.currentData()
        if data == "":
            chosen, _filter = QFileDialog.getOpenFileName(
                self,
                "選擇對照文件",
                "",
                "支援的文件 (*.md *.markdown *.txt *.pdf)",
            )
            if chosen:
                self.open_path(chosen)
            else:
                self.reload_selector()
            return
        if isinstance(data, str) and data:
            self.open_path(data)

    def _on_sync_toggled(self, checked: bool) -> None:
        self._sync_scroll = bool(checked)
        if self._sync_scroll:
            self._sync_timer.start()
            self._sync_scroll_from_primary()
        else:
            self._sync_timer.stop()

    def _on_portal_toggled(self, checked: bool) -> None:
        self.set_portal_mode(bool(checked), persist=True)

    def set_portal_mode(self, enabled: bool, *, persist: bool = True) -> None:
        self._portal_mode = bool(enabled)
        if self._portal_button.isChecked() != self._portal_mode:
            self._portal_button.blockSignals(True)
            self._portal_button.setChecked(self._portal_mode)
            self._portal_button.blockSignals(False)
        self._portal_list.setVisible(self._portal_mode)
        if persist:
            save_portal_mode(self._portal_mode, _window_settings(self._window))
        if self._portal_mode:
            self._refresh_portal_list()
            self._portal_timer.start()
            self._portal_tick()
        else:
            self._portal_timer.stop()
            self._last_portal_target = None

    def bind_current_portal(self) -> bool:
        source = _primary_path(self._window)
        target = self._path
        if not source or not target:
            self._notify_status("請先開啟主文件與對照文件再綁定。")
            return False
        if is_unsafe_portal_path(source) or is_unsafe_portal_path(target):
            self._notify_status("無法綁定網路或裝置路徑。")
            return False
        renderer = getattr(self._window, "_renderer", None)
        source_anchor = str(getattr(renderer, "_current_anchor", "") or "")
        source_line = _primary_source_line(self._window)
        target_anchor = ""
        target_scroll = 0
        secondary = self._renderer
        if secondary is not None:
            target_anchor = str(getattr(secondary, "_current_anchor", "") or "")
            reader = getattr(secondary, "scroll_y", None)
            if callable(reader):
                target_scroll = int(reader() or 0)
        binding = new_binding(
            source_path=source,
            target_path=target,
            source_anchor=source_anchor,
            source_line=source_line,
            target_anchor=target_anchor,
            target_scroll=target_scroll,
        )
        stored = self._portal_store.add(binding) if binding is not None else None
        if stored is None:
            self._notify_status("無法加入參照綁定。")
            return False
        self._refresh_portal_list()
        self._notify_status("已綁定目前章節與對照位置。")
        return True

    def unbind_selected_portal(self) -> bool:
        item = self._portal_list.currentItem()
        binding_id = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if not isinstance(binding_id, str) or not binding_id:
            if self._portal_store.items:
                binding_id = self._portal_store.items[-1].id
            else:
                return False
        removed = self._portal_store.delete(binding_id)
        self._refresh_portal_list()
        return removed

    def follow_portal_target(self, target: PortalTarget) -> bool:
        if not self._portal_mode:
            return False
        if is_unsafe_portal_path(target.path) or is_unsafe_compare_path(target.path):
            self._notify_status("無法開啟網路或裝置路徑。")
            return False
        if self._path != target.path:
            if not self.open_path(target.path):
                return False
        self._jump_secondary(target)
        self._last_portal_target = target
        return True

    def _portal_tick(self) -> None:
        if not self._portal_mode:
            return
        source = _primary_path(self._window)
        if not source or is_unsafe_portal_path(source):
            return
        text = _primary_markdown_text(self._window, source)
        renderer = getattr(self._window, "_renderer", None)
        anchor = str(getattr(renderer, "_current_anchor", "") or "")
        line = _primary_source_line(self._window)
        target = choose_portal_target(
            portal_enabled=True,
            current_path=source,
            current_anchor=anchor,
            current_line=line,
            current_text=text,
            bindings=self._portal_store.for_source(source),
            library_files=_library_markdown_files(
                self._window, cache=self._library_file_cache
            ),
            library_roots=_library_roots(self._window),
        )
        if target is None:
            return
        previous = self._last_portal_target
        if (
            previous is not None
            and previous.path == target.path
            and previous.anchor == target.anchor
            and previous.line == target.line
            and previous.scroll == target.scroll
        ):
            return
        self.follow_portal_target(target)

    def _refresh_portal_list(self) -> None:
        self._portal_list.clear()
        source = _primary_path(self._window)
        for binding in self._portal_store.for_source(source or ""):
            label = (
                f"{Path(binding.source_path).name}"
                f"#{binding.source_anchor or binding.source_line}"
                f" → {Path(binding.target_path).name}"
            )
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, binding.id)
            item.setToolTip(f"{binding.source_path} → {binding.target_path}")
            self._portal_list.addItem(item)

    def _jump_secondary(self, target: PortalTarget) -> None:
        renderer = self._renderer
        if renderer is None:
            return
        if target.line > 0:
            reveal = getattr(renderer, "reveal_source_line_after_load", None)
            if callable(reveal):
                reveal(target.line)
                return
        if target.anchor:
            scroll_to = getattr(renderer, "scroll_to", None)
            if callable(scroll_to):
                scroll_to(target.anchor)
                return
        if target.scroll > 0:
            setter = getattr(renderer, "set_scroll_y", None)
            if callable(setter):
                setter(target.scroll)

    def _on_document_changed(self, *_args) -> None:
        self._debounce.start()

    def _watch_document(self, document: QTextDocument | None) -> None:
        if self._watched_document is document:
            return
        if self._watched_document is not None:
            try:
                self._watched_document.contentsChange.disconnect(
                    self._on_document_changed
                )
            except (RuntimeError, TypeError):
                pass
        self._watched_document = document
        if document is not None:
            document.contentsChange.connect(self._on_document_changed)

    def _ensure_renderer(self):
        if self._renderer is None:
            renderer = create_renderer_view()
            set_inline = getattr(renderer, "set_inline_edit_enabled", None)
            if callable(set_inline):
                set_inline(False)
            set_zoom = getattr(renderer, "set_zoom", None)
            zoom = getattr(self._window, "_content_zoom", 1.0)
            if callable(set_zoom):
                set_zoom(zoom)
            set_theme = getattr(renderer, "set_theme", None)
            theme_name = getattr(self._window, "_theme_name", "light")
            if callable(set_theme):
                set_theme(theme_name)
            self._stack.addWidget(renderer)
            self._renderer = renderer
        return self._renderer

    def _ensure_pdf_view(self):
        if self._pdf_view is None:
            pdf_view = create_pdf_view()
            self._stack.addWidget(pdf_view)
            self._pdf_view = pdf_view
        return self._pdf_view

    def _ensure_text_view(self) -> QPlainTextEdit:
        if self._text_view is None:
            view = QPlainTextEdit(self)
            view.setObjectName("compareTextView")
            view.setReadOnly(True)
            view.setUndoRedoEnabled(False)
            self._stack.addWidget(view)
            self._text_view = view
        return self._text_view

    def _show_markdown(self, text: str, path: str) -> None:
        renderer = self._ensure_renderer()
        self._stack.setCurrentWidget(renderer)
        theme_name = getattr(self._window, "_theme_name", "light")
        parent = Path(path).parent
        base = QUrl.fromLocalFile(str(parent) + "/")
        render_text = getattr(renderer, "render_markdown_text", None)
        if callable(render_text):
            render_text(
                text,
                theme_name,
                title=Path(path).stem,
                base_url=base,
            )
            return
        load_file = getattr(renderer, "load_file", None)
        if callable(load_file):
            load_file(path)

    def _show_text(self, text: str) -> None:
        view = self._ensure_text_view()
        if view.toPlainText() != text:
            view.setPlainText(text)
        view.setReadOnly(True)
        self._stack.setCurrentWidget(view)

    def _show_pdf(self, path: str) -> None:
        pdf_view = self._ensure_pdf_view()
        load = getattr(pdf_view, "load", None)
        if callable(load):
            load(path)
        self._stack.setCurrentWidget(pdf_view)
        self._clear_status()

    def _show_status(self, message: str) -> None:
        self._status_message = message
        self._status.setText(message)
        self._status.show()
        self._stack.setCurrentWidget(self._placeholder)

    def _clear_status(self) -> None:
        self._status_message = ""
        self._status.clear()
        self._status.hide()

    def _set_header(self, title: str, *, unsaved: bool) -> None:
        self._title.setText(title or _EMPTY_TITLE)
        self._badge.setVisible(bool(unsaved))

    def _notify_status(self, message: str) -> None:
        status_bar = getattr(self._window, "statusBar", None)
        if callable(status_bar):
            status_bar().showMessage(message, 5000)

    def _sync_scroll_from_primary(self) -> None:
        if not self._sync_scroll:
            return
        ratio = _primary_scroll_ratio(self._window)
        if ratio is None:
            return
        target = self._renderer or self._pdf_view or self._text_view
        if target is None:
            return
        scroll_to_ratio = getattr(target, "scroll_to_ratio", None)
        if callable(scroll_to_ratio):
            scroll_to_ratio(ratio)
            return
        bar = getattr(target, "verticalScrollBar", lambda: None)()
        if bar is not None and bar.maximum() > 0:
            bar.setValue(int(round(ratio * bar.maximum())))


class _FocusFilter(QObject):
    def __init__(self, window):
        super().__init__(window)
        self._window = window

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            QTimer.singleShot(0, lambda: update_focus_indicators(self._window))
        return super().eventFilter(watched, event)


def install(window) -> None:
    """Wrap the document workspace in a splitter without creating compare views."""
    if getattr(window, "_compare_split", None) is not None:
        return
    workspace = window._workspace
    splitter = window._splitter
    host = QSplitter(Qt.Orientation.Horizontal)
    host.setObjectName("compareSplit")
    host.setHandleWidth(4)
    host.setChildrenCollapsible(False)
    workspace.setParent(None)
    host.addWidget(workspace)
    host.setStretchFactor(0, 1)
    splitter.addWidget(host)
    splitter.setStretchFactor(1, 1)
    window._compare_split = host
    window._compare_pane = None
    window._compare_open = False
    window._compare_focus_filter = _FocusFilter(window)
    window.installEventFilter(window._compare_focus_filter)
    tab_bar = getattr(window, "_tab_bar", None)
    if tab_bar is not None:
        tab_bar.tabsChanged.connect(lambda: on_tabs_changed(window))
        tab_bar.currentChanged.connect(lambda _index: on_tabs_changed(window))
    _set_focus_shortcut_enabled(window, False)
    _refresh_compare_actions(window)


def toggle_compare_pane(window) -> None:
    if getattr(window, "_compare_open", False):
        close_compare_pane(window)
        return
    path = getattr(window, "_active_path", None) or (
        str(window._current_file) if getattr(window, "_current_file", None) else None
    )
    open_compare_path(window, path)


def open_compare_path(window, path: str | Path | None) -> None:
    install(window)
    pane = _ensure_pane(window)
    host = window._compare_split
    if host.indexOf(pane) < 0:
        host.addWidget(pane)
        host.setStretchFactor(1, 1)
    pane.show()
    window._compare_open = True
    pane.reload_selector()
    if path:
        pane.open_path(path)
    else:
        pane.open_path(None)
    _restore_split_ratio(window)
    _set_focus_shortcut_enabled(window, True)
    _refresh_compare_actions(window)
    update_focus_indicators(window)
    pane.setFocus(Qt.FocusReason.OtherFocusReason)


def close_compare_pane(window) -> None:
    pane = getattr(window, "_compare_pane", None)
    if pane is None and not getattr(window, "_compare_open", False):
        _focus_primary(window)
        return
    _save_split_ratio(window)
    if pane is not None:
        pane.release_views()
        pane.hide()
    window._compare_open = False
    _set_focus_shortcut_enabled(window, False)
    _refresh_compare_actions(window)
    update_focus_indicators(window)
    _focus_primary(window)


def toggle_compare_focus(window) -> None:
    if not getattr(window, "_compare_open", False):
        return
    pane = getattr(window, "_compare_pane", None)
    if pane is None:
        return
    if pane._contains_focus():
        _focus_primary(window)
    else:
        pane.setFocus(Qt.FocusReason.OtherFocusReason)
    update_focus_indicators(window)


def release(window) -> None:
    """Drop secondary views when the window itself is closing."""
    pane = getattr(window, "_compare_pane", None)
    if pane is not None:
        pane.release_views()
    window._compare_open = False


def refresh_theme(window) -> None:
    pane = getattr(window, "_compare_pane", None)
    if pane is not None:
        pane.refresh_theme()
    update_focus_indicators(window)


def on_tabs_changed(window) -> None:
    pane = getattr(window, "_compare_pane", None)
    if pane is None or not getattr(window, "_compare_open", False):
        return
    pane.reload_selector()
    pane.refresh_from_source()


def update_focus_indicators(window) -> None:
    active = bool(getattr(window, "_compare_open", False))
    workspace = getattr(window, "_workspace", None)
    pane = getattr(window, "_compare_pane", None)
    theme = getattr(window, "_theme", None)
    accent = getattr(theme, "accent", "#456b9e")
    focused = QApplication.focusWidget()
    primary_focused = bool(
        workspace is not None
        and focused is not None
        and (focused is workspace or workspace.isAncestorOf(focused))
    )
    compare_focused = bool(pane is not None and pane._contains_focus())
    if workspace is not None:
        if active and primary_focused:
            workspace.setStyleSheet(
                f"QWidget#rendererWorkspace {{ border: 2px solid {accent}; }}"
            )
        else:
            workspace.setStyleSheet("")
    if pane is not None:
        pane.set_active_indicator(active and compare_focused)


def _ensure_pane(window) -> ComparePane:
    pane = getattr(window, "_compare_pane", None)
    if pane is None:
        pane = ComparePane(window)
        window._compare_pane = pane
        pane.installEventFilter(window._compare_focus_filter)
    return pane


def _focus_primary(window) -> None:
    workspace = getattr(window, "_workspace", None)
    stack = getattr(window, "_stack", None)
    target = None
    if stack is not None:
        target = stack.currentWidget()
    if target is None:
        target = workspace
    if target is not None:
        target.setFocus(Qt.FocusReason.OtherFocusReason)


def _window_settings(window) -> QSettings | None:
    settings = getattr(window, "_settings", None)
    if isinstance(settings, QSettings):
        return settings
    tools = getattr(window, "_reading_tools", None)
    tool_settings = getattr(tools, "settings", None)
    return tool_settings if isinstance(tool_settings, QSettings) else None


def _primary_path(window) -> str:
    path = getattr(window, "_current_file", None) or getattr(window, "_active_path", None)
    return str(path) if path else ""


def _primary_source_line(window) -> int:
    renderer = getattr(window, "_renderer", None)
    anchor = getattr(renderer, "_scroll_anchor", None)
    if isinstance(anchor, dict):
        line = anchor.get("line")
        if isinstance(line, int) and not isinstance(line, bool) and line > 0:
            return line
    return 1


def _primary_markdown_text(window, path: str) -> str:
    if is_unsafe_portal_path(path) or is_unsafe_compare_path(path):
        return ""
    state = (getattr(window, "_tab_state", None) or {}).get(path) or {}
    document = state.get("editor_document") if isinstance(state, dict) else None
    if isinstance(document, QTextDocument):
        return document.toPlainText()
    editor = getattr(window, "_editor", None)
    if (
        getattr(window, "_edit_mode", False)
        and editor is not None
        and str(getattr(window, "_active_path", "") or "") == path
    ):
        live = editor.document()
        if isinstance(live, QTextDocument):
            return live.toPlainText()
    try:
        loaded = read_text_detailed(Path(path))
    except OSError:
        return ""
    return loaded[0] if loaded else ""


def _library_roots(window) -> list[Path]:
    provider = getattr(window, "_link_roots", None)
    if not callable(provider):
        return []
    try:
        return list(provider() or [])
    except (OSError, RuntimeError, TypeError, ValueError):
        return []


def _resolved_library_path(path: str | Path) -> Path | None:
    if is_unsafe_portal_path(path):
        return None
    try:
        resolved = Path(path).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return None
    if is_unsafe_portal_path(resolved):
        return None
    return resolved


def _library_cache_signature(roots: list[Path]) -> tuple[tuple[str, float], ...]:
    signature: list[tuple[str, float]] = []
    for root in roots:
        resolved = _resolved_library_path(root)
        if resolved is None:
            continue
        try:
            mtime = resolved.stat().st_mtime
        except OSError:
            mtime = 0.0
        signature.append((os.path.normcase(str(resolved)), mtime))
    return tuple(signature)


def _library_markdown_files(
    window,
    *,
    cache: dict[str, object] | None = None,
    now: float | None = None,
    limit: int = LIBRARY_FILE_LIMIT,
) -> list[Path]:
    roots = _library_roots(window)
    stamp = time.monotonic() if now is None else now
    signature = _library_cache_signature(roots)
    if cache is not None:
        cached_files = cache.get("files")
        cached_at = cache.get("at")
        if (
            cache.get("signature") == signature
            and isinstance(cached_files, list)
            and isinstance(cached_at, (int, float))
            and stamp - float(cached_at) <= LIBRARY_CACHE_TTL_S
        ):
            return list(cached_files)
    files: list[Path] = []
    seen: set[str] = set()
    capped = max(1, int(limit))
    for root in roots:
        folder = _resolved_library_path(root)
        if folder is None:
            continue
        try:
            if not folder.is_dir():
                continue
        except OSError:
            continue
        for dirpath, dirnames, filenames in os.walk(folder):
            resolved_dir = _resolved_library_path(dirpath)
            if resolved_dir is None:
                dirnames[:] = []
                continue
            dirnames[:] = [
                name
                for name in dirnames
                if _resolved_library_path(Path(dirpath) / name) is not None
            ]
            for filename in filenames:
                if not filename.lower().endswith((".md", ".markdown")):
                    continue
                path = _resolved_library_path(Path(dirpath) / filename)
                if path is None:
                    continue
                key = os.path.normcase(str(path))
                if key in seen:
                    continue
                seen.add(key)
                files.append(path)
                if len(files) >= capped:
                    if cache is not None:
                        cache["files"] = list(files)
                        cache["signature"] = signature
                        cache["at"] = stamp
                    return files
    if cache is not None:
        cache["files"] = list(files)
        cache["signature"] = signature
        cache["at"] = stamp
    return files


def _primary_scroll_ratio(window) -> float | None:
    if getattr(window, "_edit_mode", False):
        editor = getattr(window, "_editor", None)
        if editor is not None:
            bar = editor.verticalScrollBar()
            maximum = bar.maximum()
            return 0.0 if maximum <= 0 else bar.value() / maximum
    kind = getattr(window, "_current_kind", "")
    if kind == "pdf":
        pdf_view = getattr(window, "_pdf_view", None)
        bar = getattr(pdf_view, "verticalScrollBar", lambda: None)()
        if bar is not None:
            maximum = bar.maximum()
            return 0.0 if maximum <= 0 else bar.value() / maximum
        return 0.0
    renderer = getattr(window, "_renderer", None)
    scroll_y = getattr(renderer, "scroll_y", None)
    if callable(scroll_y):
        # RendererView reports pixels; ratio is unknown without content size.
        # Fall back to a stored preview ratio when the window already tracks one.
        stored = getattr(window, "_preview_scroll_ratio", None)
        if isinstance(stored, (int, float)):
            return max(0.0, min(1.0, float(stored)))
        return 0.0
    return None


def _set_focus_shortcut_enabled(window, enabled: bool) -> None:
    for shortcut in getattr(window, "_registered_shortcuts", []) or []:
        if shortcut.property("commandId") == "view.compare_focus":
            shortcut.setEnabled(bool(enabled))


def _refresh_compare_actions(window) -> None:
    opened = bool(getattr(window, "_compare_open", False))
    close_action = getattr(window, "_compare_close_action", None)
    if close_action is not None:
        close_action.setEnabled(opened)
    toggle_action = getattr(window, "_compare_toggle_action", None)
    if toggle_action is not None:
        toggle_action.setEnabled(True)


def _restore_split_ratio(window) -> None:
    from . import session_state

    host = getattr(window, "_compare_split", None)
    if host is None:
        return
    ratio = session_state.load_compare_split_ratio()
    total = max(sum(host.sizes()), host.width(), 2)
    if ratio is None:
        host.setSizes([total // 2, total - total // 2])
        return
    left = max(1, int(round(total * (1.0 - ratio))))
    right = max(1, total - left)
    host.setSizes([left, right])


def _save_split_ratio(window) -> None:
    from . import session_state

    host = getattr(window, "_compare_split", None)
    if host is None:
        return
    sizes = host.sizes()
    if len(sizes) < 2:
        return
    total = sum(sizes)
    if total <= 0:
        return
    session_state.save_compare_split_ratio(sizes[1] / total)
