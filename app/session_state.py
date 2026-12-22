"""Session persistence helpers delegated from MainWindow."""

import json
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSettings, QTimer
from PySide6.QtWidgets import QDialog

from .content_zoom import ZOOM_FACTORS, clamp_zoom_factor
from .document_tabs import tab_path_key
from .edit_backend import (
    PREVIEW_DOUBLE_CLICK_SETTINGS_KEY as PREVIEW_DOUBLE_CLICK_KEY,
)
from .edit_backend import (
    SETTINGS_KEY as EDIT_BACKEND_KEY,
)
from .edit_backend import (
    SPLIT_BACKEND,
    WYSIWYG_BACKEND,
    normalize_backend,
    normalize_preview_double_click,
)
from .file_types import document_kind, is_markdown, is_supported_document
from .md_converter import set_user_css
from .portal_refs import migrate_portal_bindings
from .reading_bookmarks import migrate_reading_bookmarks
from .reading_list import migrate_reading_list
from .reading_position import bind_renderer as bind_markdown_reading_positions
from .reading_position import migrate_reading_positions
from .reading_style import reading_css_from_settings
from .settings_dialog import SettingsDialog
from .settings_store import APP as _APP
from .settings_store import ORG as _ORG
from .theme import PANEL_WIDTH

# Text content (Markdown / plain text / Office) and PDF zoom are remembered
# separately: text zoom scales the font, PDF zoom scales the page, so a PDF
# shrunk to fit the window must not shrink every Markdown file afterwards.
CONTENT_ZOOM_KEY = "content_zoom"
PDF_ZOOM_KEY = "pdf_zoom"
SIDEBAR_WIDTH_KEY = "sidebar_width"
COMPARE_SPLIT_RATIO_KEY = "compare_split_ratio"

DOCUMENT_EDIT_BACKENDS_KEY = "document_edit_backends_v1"
_DOCUMENT_EDIT_BACKENDS_LIMIT = 300
_DOCUMENT_EDIT_BACKEND_VALUES = {SPLIT_BACKEND, WYSIWYG_BACKEND}


class SidebarWidthState(QObject):
    """Keep a user's expanded width independently of temporary layout limits."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        raw = QSettings(_ORG, _APP).value(SIDEBAR_WIDTH_KEY, PANEL_WIDTH)
        try:
            preferred = (int(raw) if isinstance(raw, (int, float, str))
                         and not isinstance(raw, bool) else PANEL_WIDTH)
        except (TypeError, ValueError, OverflowError):
            preferred = PANEL_WIDTH
        self.preferred = preferred if 0 < preferred <= 4096 else PANEL_WIDTH
        self._applying = False
        self._layout_timer = QTimer(self)
        self._layout_timer.setSingleShot(True)
        self._layout_timer.timeout.connect(self.apply)
        window._splitter.installEventFilter(self)
        window._panel.installEventFilter(self)
        window._splitter.splitterMoved.connect(self._moved)
        self._layout_timer.start(0)

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.Show
                or (watched is self.window._splitter and event.type() == QEvent.Type.Resize)):
            self._layout_timer.start(0)
        return super().eventFilter(watched, event)

    def apply(self):
        window = self.window
        if window._panel.isHidden():
            return
        splitter = window._splitter
        available = max(0, splitter.width() - splitter.handleWidth())
        if available <= 0:
            return
        panel_minimum = max(0, window._panel.minimumWidth())
        panel_maximum = window._panel.maximumWidth()
        reader = splitter.widget(1)
        reader_minimum = max(320, reader.minimumWidth(), reader.minimumSizeHint().width())
        maximum = min(panel_maximum, max(panel_minimum, available - reader_minimum))
        width = max(panel_minimum, min(self.preferred, maximum))
        self._applying = True
        try:
            splitter.setSizes([width, max(1, available - width)])
        finally:
            self._applying = False

    def _moved(self, _position, _index):
        window = self.window
        if self._applying or window._panel.isHidden():
            return
        width = window._splitter.sizes()[0]
        if width > 0:
            self.preferred = width
            if not window._is_detached:
                self.save()

    def save(self, settings=None):
        settings = settings if settings is not None else QSettings(_ORG, _APP)
        settings.setValue(SIDEBAR_WIDTH_KEY, self.preferred)


def _document_backend_path_key(path) -> str | None:
    """Return the exact app-state key for a Markdown path, if supported."""
    try:
        key = str(Path(path))
    except (TypeError, ValueError, OSError):
        return None
    return key if key and is_markdown(key) else None


def _document_edit_backends() -> dict[str, str]:
    """Read and sanitize the per-document backend map from QSettings."""
    raw = QSettings(_ORG, _APP).value(DOCUMENT_EDIT_BACKENDS_KEY)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}

    cleaned = {
        key: backend
        for key, backend in data.items()
        if isinstance(key, str)
        and is_markdown(key)
        and backend in _DOCUMENT_EDIT_BACKEND_VALUES
    }
    if len(cleaned) > _DOCUMENT_EDIT_BACKENDS_LIMIT:
        cleaned = dict(
            list(cleaned.items())[-_DOCUMENT_EDIT_BACKENDS_LIMIT:]
        )
    return cleaned


def _save_document_edit_backends(backends: dict[str, str]) -> None:
    QSettings(_ORG, _APP).setValue(
        DOCUMENT_EDIT_BACKENDS_KEY,
        json.dumps(backends, ensure_ascii=False),
    )


def load_document_edit_backend(path) -> str | None:
    """Return a Markdown document's remembered backend, if it has one."""
    key = _document_backend_path_key(path)
    if key is None:
        return None
    return _document_edit_backends().get(key)


def remember_document_edit_backend(path, backend: str) -> None:
    """Remember one Markdown backend, refreshing its bounded insertion order."""
    key = _document_backend_path_key(path)
    if key is None or backend not in _DOCUMENT_EDIT_BACKEND_VALUES:
        return
    backends = _document_edit_backends()
    backends.pop(key, None)
    backends[key] = backend
    while len(backends) > _DOCUMENT_EDIT_BACKENDS_LIMIT:
        backends.pop(next(iter(backends)))
    _save_document_edit_backends(backends)


def migrate_document_edit_backends(mapping) -> None:
    """Move remembered backend entries alongside renamed Markdown paths."""
    if not isinstance(mapping, dict):
        return
    backends = _document_edit_backends()
    changed = False
    for old_path, new_path in mapping.items():
        old_key = _document_backend_path_key(old_path)
        if old_key is None or old_key not in backends:
            continue
        backend = backends.pop(old_key)
        changed = True
        new_key = _document_backend_path_key(new_path)
        if new_key is None:
            continue
        backends.pop(new_key, None)
        backends[new_key] = backend
    if changed:
        while len(backends) > _DOCUMENT_EDIT_BACKENDS_LIMIT:
            backends.pop(next(iter(backends)))
        _save_document_edit_backends(backends)


def forget_document_edit_backends(paths) -> None:
    """Forget remembered backend entries for one path or an iterable of paths."""
    if isinstance(paths, (str, Path)):
        paths = (paths,)
    try:
        iterator = iter(paths)
    except TypeError:
        return
    backends = _document_edit_backends()
    changed = False
    for path in iterator:
        key = _document_backend_path_key(path)
        if key is not None and key in backends:
            del backends[key]
            changed = True
    if changed:
        _save_document_edit_backends(backends)


def load_compare_split_ratio(settings=None) -> float | None:
    """Return a stored compare-pane ratio, or None when missing/invalid."""
    settings = settings if settings is not None else QSettings(_ORG, _APP)
    raw = settings.value(COMPARE_SPLIT_RATIO_KEY)
    try:
        ratio = float(raw)
    except (TypeError, ValueError):
        return None
    if ratio != ratio or ratio <= 0.15 or ratio >= 0.85:
        return None
    return ratio


def save_compare_split_ratio(ratio: float, settings=None) -> None:
    """Persist the compare splitter ratio without touching tab/session keys."""
    try:
        value = float(ratio)
    except (TypeError, ValueError):
        return
    if value != value or value <= 0.15 or value >= 0.85:
        return
    settings = settings if settings is not None else QSettings(_ORG, _APP)
    settings.setValue(COMPARE_SPLIT_RATIO_KEY, value)


def restore_geometry(window):
    settings = QSettings(_ORG, _APP)
    geometry = settings.value("geometry")
    if geometry:
        window.restoreGeometry(geometry)
    else:
        window.resize(1200, 750)


def restore_file_tree_state(window):
    """Re-open the file tree the way it looked last session."""
    raw = QSettings(_ORG, _APP).value("file_tree_state")
    if not raw:
        return
    try:
        state = json.loads(raw)
    except (ValueError, TypeError):
        return
    if isinstance(state, dict):
        window._panel.file_browser.restore_tree_state(state)


def _session_path_key(path: str) -> str:
    return tab_path_key(path)


def restore_last_session(window, file_arg: str = ""):
    """Restore all tabs, loading only the requested or previously active file."""
    was_restoring = getattr(window, "_restoring_session", False)
    window._restoring_session = True
    timer = getattr(window, "_session_save_timer", None)
    if timer is not None:
        timer.stop()
    try:
        _restore_session_documents(window, file_arg)
    finally:
        window._restoring_session = was_restoring
    if not was_restoring:
        schedule = getattr(window, "_schedule_session_save", None)
        if callable(schedule):
            schedule()
    show_pending_recovery(window)


def _restore_session_documents(window, file_arg: str):
    restore_file_tree_state(window)
    settings = QSettings(_ORG, _APP)
    raw = settings.value("open_tabs")
    paths = None
    if raw:
        try:
            paths = json.loads(raw)
        except (ValueError, TypeError):
            paths = None
    paths, recovered_mapping = _recover_relocations(window, settings, paths, file_arg)
    recovery_store = getattr(window, "_recovery_store", None)

    def available(path) -> bool:
        if not isinstance(path, str) or not path or not is_supported_document(path):
            return False
        try:
            if Path(path).is_file():
                return True
            if recovery_store is None:
                return False
            return recovery_store.load(path) is not None
        except (OSError, ValueError):
            return False

    # An explicit [] means the user closed every tab. Only absent/malformed
    # tab lists may fall back to the single-file setting from old releases.
    if not isinstance(paths, list):
        last = settings.value("last_file")
        paths = [last] if available(last) else []
    try:
        active = int(settings.value("active_tab", 0))
    except (ValueError, TypeError):
        active = 0
    active = max(0, min(active, len(paths) - 1))
    preferred = settings.value("active_tab_path")
    preferred = recovered_mapping.get(preferred, preferred)
    file_arg = recovered_mapping.get(file_arg, file_arg)
    if not isinstance(preferred, str) or preferred not in paths:
        preferred = paths[active] if paths else None
    # Resolve identity before filtering missing files, so deleting an earlier
    # tab does not silently activate the following document instead.
    known = {
        _session_path_key(p): p
        for i in range(window.tab_bar.count())
        if isinstance(p := window.tab_bar.tabData(i), str) and p
    }
    for path in paths:
        if not available(path):
            continue
        key = _session_path_key(path)
        if key not in known:
            window._add_tab(Path(path), document_kind(Path(path)))
            known[key] = path
    if file_arg and Path(file_arg).is_dir():
        # A folder launch registers/reveals the library; tabs restore as usual.
        window.open_folder(Path(file_arg))
        file_arg = ""
    if file_arg:
        # A file-manager launch selects its file while keeping the old tabs.
        # Reuse saved path spelling for case-insensitive Windows duplicates.
        window.open_path(known.get(_session_path_key(file_arg), file_arg))
        return
    if window.tab_bar.count():
        restored = [window.tab_bar.tabData(i) for i in range(window.tab_bar.count())]
        preferred = known.get(_session_path_key(preferred)) if isinstance(preferred, str) and preferred else None
        active = restored.index(preferred) if preferred in restored else 0
        window._tab_guard = True
        window.tab_bar.setCurrentIndex(active)
        window._tab_guard = False
        window._activate_tab(active)


def _recover_relocations(window, settings, paths, file_arg):
    """Replay durable file transactions before filtering session paths."""
    from .relocation_journal import recover_pending_relocations

    browser = window._panel.file_browser
    roots = list(browser.library_roots() or [])
    known = list(paths) if isinstance(paths, list) else []
    known.extend([settings.value("last_file"), file_arg])
    roots.extend(Path(path).parent for path in known if isinstance(path, str) and path)
    mapping = {}
    problems = []
    for result in recover_pending_relocations(roots):
        if result.status == "committed":
            mapping[str(result.source)] = str(result.target)
        elif result.status == "needs_attention":
            problems.append(f"{result.manifest}\n" + "\n".join(result.issues))
    store = getattr(window, "_recovery_store", None)
    for old, new in mapping.items():
        if store is None:
            continue
        snapshot = store.load(old)
        if snapshot is None:
            continue
        if store.load(new) is not None:
            problems.append(f"搬移前後都有復原草稿，已保留雙方：\n{old}\n{new}")
            continue
        try:
            store.save(new, snapshot.draft, encoding=snapshot.encoding, newline=snapshot.newline,
                       cursor=snapshot.cursor, anchor=snapshot.anchor, scroll=snapshot.scroll,
                       source_signature=snapshot.signature_pair, updated_at=snapshot.updated_at)
            store.discard(old)
        except OSError as exc:
            problems.append(f"原路徑草稿已保留：{old}\n{exc}")
    if mapping:
        migrate_document_edit_backends(mapping)
        migrate_reading_positions(mapping, settings)
        migrate_reading_bookmarks(mapping, settings)
        migrate_reading_list(mapping, settings)
        migrate_portal_bindings(mapping, settings)
        window._panel.recent.migrate_paths(mapping)
        pinned = settings.value("pinned_tabs", []) or []
        if isinstance(pinned, str):
            pinned = [pinned]
        if isinstance(pinned, (list, tuple)):
            settings.setValue("pinned_tabs", [mapping.get(path, path) for path in pinned])
        if isinstance(paths, list):
            paths = [mapping.get(path, path) for path in paths]
        settings.setValue("last_file", mapping.get(settings.value("last_file"), settings.value("last_file", "")))
    if problems:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(window, "有搬移交易需要檢查",
                            "已保留可復原資料，請檢查下列位置：\n\n" + "\n\n".join(problems))
    return paths, mapping


def restore_startup(window, file_arg: str = ""):
    """A CLI file takes focus without replacing the previous workspace."""
    restore_last_session(window, file_arg)


def save_open_tabs(window, settings=None) -> None:
    """Checkpoint tab identity/order without serializing editor buffers."""
    if window._is_detached or getattr(window, "_restoring_session", False):
        return
    settings = settings if settings is not None else QSettings(_ORG, _APP)
    paths = [
        p for i in range(window.tab_bar.count())
        if isinstance(p := window.tab_bar.tabData(i), str) and p
    ]
    active_path = window._active_path
    if active_path not in paths:
        active_path = window.tab_bar.tabData(window.tab_bar.currentIndex())
    active = paths.index(active_path) if active_path in paths else -1
    values = {
        "open_tabs": json.dumps(paths, ensure_ascii=False),
        "active_tab": active,
        "active_tab_path": active_path or "",
        "pinned_tabs": [path for path in paths if getattr(window, "_tab_state", {}).get(path, {}).get("pinned")],
    }
    for key, value in values.items():
        if settings.value(key) != value:
            settings.setValue(key, value)
    if active_path:
        settings.setValue("last_file", active_path)
    else:
        settings.remove("last_file")
    # Persist checkpoints even when no closeEvent arrives (e.g. a crash).
    settings.sync()
    if settings.status() != settings.Status.NoError:
        window.statusBar().showMessage("無法儲存開啟分頁紀錄，請檢查設定檔的寫入權限。", 6000)


def show_pending_recovery(window, *, notify_empty: bool = False):
    """Show one non-modal recovery inbox, reusable after choosing Later."""
    from .recovery_browser import RecoveryBrowser, pending_recovery_snapshots

    dialog = getattr(window, "_recovery_browser", None)
    snapshots = pending_recovery_snapshots(window)
    if not snapshots:
        if dialog is not None:
            dialog.close()
        if notify_empty:
            window.statusBar().showMessage("目前沒有待復原草稿。", 5000)
        return None
    if dialog is None:
        dialog = RecoveryBrowser(window, snapshots)
        window._recovery_browser = dialog
    else:
        dialog.refresh(snapshots)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog


def bind_markdown_reading_memory(renderer) -> None:
    """Persist Markdown anchors beside ``pdf_last_pages`` and restore them on load."""
    bind_markdown_reading_positions(renderer)


def pdf_pages_map() -> dict:
    raw = QSettings(_ORG, _APP).value("pdf_last_pages")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_pdf_page(window, page0: int):
    if not window.current_file:
        return
    pages = pdf_pages_map()
    pages[str(window.current_file)] = int(page0)
    if len(pages) > 200:
        for key in list(pages)[:-200]:
            del pages[key]
    QSettings(_ORG, _APP).setValue("pdf_last_pages", json.dumps(pages))


def save_active_view_state(window):
    """Capture the outgoing tab's view position before switching away."""
    if not window._active_path:
        return
    state = window._tab_state.get(window._active_path)
    if not state:
        return
    if state.get("kind") == "markdown":
        # Last value from the renderer's scroll poll (PDF page persists via
        # pdf_last_pages on page_changed, so nothing to capture for PDFs).
        state["scroll"] = window.renderer.scroll_y()


def load_user_css(window, reload: bool = False):
    path = QSettings(_ORG, _APP).value("custom_css_path", "") or ""
    css = ""
    if path:
        try:
            css = Path(path).read_text(encoding="utf-8")
        except OSError:
            css = ""
    settings = QSettings(_ORG, _APP)
    set_user_css(reading_css_from_settings(settings) + "\n" + css)
    if (
        reload
        and window.current_file
        and is_markdown(window.current_file)
        and not window.edit_mode
    ):
        window.renderer.reload_current()
    elif (reload and window.current_file and is_markdown(window.current_file)
          and window.edit_mode and getattr(window, "_view_mode", "") == "split"
          and getattr(window, "_active_edit_backend", "") != WYSIWYG_BACKEND):
        window._update_preview()


def open_preferences(window):
    dialog = SettingsDialog(
        window,
        current_theme=window.theme_name,
        current_zoom=window.content_zoom,
    )
    from .accessibility import exec_with_focus_restore

    if exec_with_focus_restore(dialog) != QDialog.DialogCode.Accepted:
        return
    r = dialog.results
    window._apply_content_zoom(r["content_zoom"])
    new_theme = r.get("theme", window.theme_name)
    if new_theme != window.theme_name:
        window.theme_name = new_theme
        window._apply_theme()
    load_user_css(window, reload=True)
    if EDIT_BACKEND_KEY in r:
        # Only the *default* for tabs that have not chosen a backend of
        # their own; open tabs keep whatever they are already showing.
        window._edit_backend = normalize_backend(r[EDIT_BACKEND_KEY])
    if PREVIEW_DOUBLE_CLICK_KEY in r:
        window._preview_double_click = normalize_preview_double_click(
            r[PREVIEW_DOUBLE_CLICK_KEY]
        )
        if not window.edit_mode:
            window.renderer.set_preview_double_click_mode(
                window._preview_double_click
            )
    window._panel.file_browser.refresh_libraries()
    window._refresh_link_index(force=True)


def toggle_theme(window):
    window.theme_name = "light" if window.theme_name == "dark" else "dark"
    QSettings(_ORG, _APP).setValue("theme", window.theme_name)
    window._apply_theme()


def toggle_annotation_side_notes(window, checked=None):
    window._side_notes_visible = (
        bool(checked) if checked is not None else window._side_notes_btn.isChecked()
    )
    QSettings(_ORG, _APP).setValue(
        "annotation_side_notes_visible", window._side_notes_visible
    )
    window.renderer.set_annotation_side_notes_visible(window._side_notes_visible)
    window._refresh_icons()


def _is_zoom_stop(value: float) -> bool:
    return any(abs(value - stop) < 1e-6 for stop in ZOOM_FACTORS)


def load_zoom_preferences(settings: QSettings) -> tuple[float, float]:
    """Return ``(content_zoom, pdf_zoom)``, migrating the old shared value.

    Before PDF zoom had its own key, a PDF Ctrl+wheel zoom was written into
    ``content_zoom`` as a continuous factor and then applied to every Markdown
    file. Such a leaked value never matches a keyboard/preference stop, so on
    first run with this version it moves over to the PDF key and text content
    goes back to 100%.
    """
    content = clamp_zoom_factor(settings.value(CONTENT_ZOOM_KEY, 1.0) or 1.0)
    if settings.contains(PDF_ZOOM_KEY):
        pdf = clamp_zoom_factor(settings.value(PDF_ZOOM_KEY, 1.0) or 1.0)
    elif _is_zoom_stop(content):
        pdf = content
    else:
        pdf, content = content, 1.0
        settings.setValue(CONTENT_ZOOM_KEY, content)
        settings.setValue(PDF_ZOOM_KEY, pdf)
    return content, pdf


def apply_zoom(
    window,
    factor: float,
    *,
    sync_wysiwyg: bool = True,
):
    """Apply and persist the text content zoom (Markdown / text / Office)."""
    window.content_zoom = window.renderer.set_zoom(clamp_zoom_factor(factor))
    if window._edit_preview is not None:
        window._edit_preview.set_zoom(window.content_zoom)
    if sync_wysiwyg and window.wysiwyg_view is not None:
        window.wysiwyg_view.page().setZoomFactor(window.content_zoom)
    QSettings(_ORG, _APP).setValue(CONTENT_ZOOM_KEY, window.content_zoom)
    window.statusBar().showMessage(
        f"縮放：{round(window.content_zoom * 100)}%", 2000
    )


def apply_pdf_zoom(window, factor: float, *, sync_view: bool = True):
    """Apply and persist the PDF zoom without touching text content zoom."""
    window._pdf_zoom = clamp_zoom_factor(factor)
    if sync_view:
        window._pdf_view.set_zoom_factor(window._pdf_zoom)
    QSettings(_ORG, _APP).setValue(PDF_ZOOM_KEY, window._pdf_zoom)
    window.statusBar().showMessage(
        f"縮放：{round(window._pdf_zoom * 100)}%", 2000
    )


def close_event(window, event) -> bool:
    confirm = getattr(window, "_confirm_close_all_edits", None)
    safe_to_close = confirm() if callable(confirm) else window._confirm_discard_edits()
    if not safe_to_close:
        event.ignore()
        return False
    save_active_view_state(window)
    timer = getattr(window, "_session_save_timer", None)
    if timer is not None:
        timer.stop()
    window._session_closing = True
    if not window._is_detached:
        settings = QSettings(_ORG, _APP)
        settings.setValue("geometry", window.saveGeometry())
        sidebar = getattr(window, "_sidebar_width_state", None)
        if sidebar is not None:
            sidebar.save(settings)
        tree_state = window._panel.file_browser.tree_state()
        if isinstance(tree_state, dict):
            settings.setValue("file_tree_state", json.dumps(tree_state))
        save_open_tabs(window, settings)
    return True
