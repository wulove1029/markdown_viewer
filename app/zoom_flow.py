"""Zoom orchestration delegated from MainWindow.

Window contract: owns `_content_zoom` / `_pdf_zoom`, the preview renderer,
edit preview, Office view, PDF view, and the deferred PDF/Office zoom timers;
provides status-bar, stack, and current-document-kind hooks. The original
window methods remain callbacks, so shortcuts, signals, and test doubles
retain their existing names. QTextDocument stays the editor source of truth:
zoom only changes view scale and persisted factors, never the editor buffer.
"""

from . import edit_backend, session_state
from .content_zoom import clamp_zoom_factor, step_zoom_factor


def on_pdf_wheel_zoom_changed(self, factor: float):
    if self._current_kind != "pdf":
        return
    self._pdf_zoom = clamp_zoom_factor(factor)
    self.statusBar().showMessage(
        f"縮放：{round(self._pdf_zoom * 100)}%", 2000
    )
    self._pending_pdf_wheel_zoom = self._pdf_zoom
    self._pdf_zoom_sync_timer.start()


def commit_office_zoom(self):
    self._office_zoom_sync_timer.stop()
    factor = self._pending_office_zoom
    self._pending_office_zoom = None
    if factor is not None:
        # The visible Office page already owns this factor. Synchronize
        # hidden views and persistence without forcing a second reflow.
        session_state.apply_zoom(self, factor, sync_wysiwyg=False)


def commit_pdf_wheel_zoom(self):
    self._pdf_zoom_sync_timer.stop()
    factor = self._pending_pdf_wheel_zoom
    self._pending_pdf_wheel_zoom = None
    if factor is not None:
        # PdfView already owns the live wheel zoom. Do not send the same
        # value back into it: a newly-arrived frame may be pending while
        # this older idle timer fires, and set_zoom_factor would cancel it.
        session_state.apply_pdf_zoom(self, factor, sync_view=False)


def flush_pdf_zoom_pipeline(self):
    """Persist the last deferred zoom frame before a view transition."""
    if self._current_kind == "pdf":
        # This emits zoom_changed while the current document is still the
        # PDF, so the guarded handler can retain the final factor.
        self._pdf_view.flush_pending_wheel_zoom()
    if self._pending_pdf_wheel_zoom is not None:
        self._commit_pdf_wheel_zoom()
    if self._pending_office_zoom is not None:
        self._commit_office_zoom()


def on_wysiwyg_zoom_requested(self, steps: int) -> None:
    """Apply one coalesced Office wheel gesture to canonical page zoom."""
    if (
        self._wysiwyg_view is None
        or self._stack.currentWidget() is not self._wysiwyg_view
        or self._active_edit_backend != edit_backend.WYSIWYG_BACKEND
    ):
        return
    target = step_zoom_factor(self._content_zoom, steps)
    if abs(target - self._content_zoom) < 1e-6:
        return
    self._apply_zoom(target)


def active_zoom(self) -> float:
    """The zoom the View menu and Ctrl+=/- act on: PDF or text content."""
    if self._current_kind == "pdf":
        return self._pdf_zoom
    return self._content_zoom


def apply_zoom(self, factor: float):
    """Zoom whatever is on screen: the PDF, or the text content views."""
    if self._current_kind == "pdf":
        self._pdf_zoom_sync_timer.stop()
        self._pending_pdf_wheel_zoom = None
        session_state.apply_pdf_zoom(self, factor)
        return
    self._apply_content_zoom(factor)


def apply_content_zoom(self, factor: float):
    """Zoom Markdown / text / Office views; PDF zoom is left alone."""
    target = clamp_zoom_factor(factor)
    active_office = (
        self._wysiwyg_view is not None
        and self._stack.currentWidget() is self._wysiwyg_view
        and self._active_edit_backend == edit_backend.WYSIWYG_BACKEND
    )
    if active_office:
        self._content_zoom = target
        self._wysiwyg_view.page().setZoomFactor(target)
        self.statusBar().showMessage(
            f"縮放：{round(target * 100)}%", 2000
        )
        self._pending_office_zoom = target
        self._office_zoom_sync_timer.start()
        return

    if self._pending_office_zoom is not None:
        self._commit_office_zoom()
    session_state.apply_zoom(self, target)


def zoom_in(self):
    self._apply_zoom(step_zoom_factor(self._active_zoom(), 1))


def zoom_out(self):
    self._apply_zoom(step_zoom_factor(self._active_zoom(), -1))


def zoom_reset(self):
    self._apply_zoom(1.0)
