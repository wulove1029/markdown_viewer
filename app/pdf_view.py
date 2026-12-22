"""Custom paged PDF viewer with text selection, copy, and persistent highlights.

The previous implementation wrapped Qt's ``QPdfView`` widget, which renders and
searches PDFs but exposes **no** interactive text selection and no widget->page
coordinate transform — so copying text or drawing a highlight over the exact
selected glyphs was impossible (see the old ``pdf_notes.py`` note).

This version owns the page layout in a ``QAbstractScrollArea`` and uses an
asynchronous full-page/tile raster pipeline. Cached pixels provide an immediate
zoom preview while exact visible regions render away from the GUI thread.
Because we own the layout, mapping a mouse position to a page coordinate is
exact, which unlocks:

* drag-to-select text (``QPdfDocument.getSelection`` in PDF-point space),
* Ctrl+C / context-menu copy,
* colored highlights that pin to the selected text geometry and persist.

The public API (``load``/``search``/``jump_to_page``/``set_zoom_factor`` …) is
kept identical to the old widget so the surrounding window wiring — sidebar TOC,
shared search bar, remembered page, zoom — keeps working unchanged. Search reuses
``QPdfSearchModel`` purely as a (still asynchronous) result model; we draw the
hit rectangles ourselves.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, OrderedDict
from math import ceil, floor
from pathlib import Path
from threading import Event
from time import perf_counter

from PySide6.QtCore import (
    QElapsedTimer,
    QEvent,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QRunnable,
    QSize,
    QSizeF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QCursor, QImage, QKeySequence, QPainter, QPen, QPixmap
from PySide6.QtPdf import QPdfDocument, QPdfSearchModel
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QInputDialog,
    QLineEdit,
    QMenu,
    QMessageBox,
    QRubberBand,
    QToolButton,
    QToolTip,
)

# PyMuPDF is only needed for outline extraction, yet importing it costs about
# half a second on a cold start (native DLLs), so it is loaded on first use
# instead of at startup: most sessions begin with a Markdown file, not a PDF.
from . import pdf_annotation_overlay, pdf_metadata_cache
from .pdf_annotation_card import PdfAnnotationCard
from .pdf_embedded_annotations import (
    build_annotation_threads,
    extract_embedded_annotations,
)
from .pdf_embedded_annotations import (
    tooltip_text as embedded_annotation_tooltip,
)
from .pdf_highlights import DEFAULT_COLOR
from .pdf_jump_preview import PdfJumpPreview
from .pdf_night import next_night_mode, normalize_night_mode, recolor_image
from .pdf_page_transform import (
    PageFrame,
    crop_from_content_bounds,
    detect_margin_crop,
    display_point_size,
    display_point_to_page,
    grid_crop_to_points,
    layout_document,
    page_point_to_display,
    page_rect_to_display,
    rotate_clockwise,
    rotate_counterclockwise,
)
from .pdf_reading_prefs import (
    PdfReadingPrefs,
    load_pdf_reading_prefs,
    save_pdf_reading_prefs,
)
from .pdf_render_cache import PdfRenderCache, PdfRenderMeta
from .pdf_render_scheduler import PdfRenderScheduler, PdfRenderSpec
from .pdf_ruler import ruler_geometry, step_ruler
from .pdf_smart_jump import (
    JumpTarget,
    page_words,
    parse_reference_words,
    place_preview,
    reference_at,
    render_target_png,
    resolve_reference,
    scan_document_targets,
    should_preview,
)
from .pdf_thumbnails import THUMB_WIDTH, PdfThumbnailSidebar
from .pymupdf_loader import load_pymupdf as _pymupdf
from .theme import LIGHT, Theme, menu_stylesheet
from .worker_relay import WorkerRelay


def _brightness_grid(image: QImage, max_side: int = 180) -> list[list[int]]:
    """Downsample *image* to a small brightness grid for margin detection."""
    width = max(1, image.width())
    height = max(1, image.height())
    scale = min(1.0, max_side / max(width, height))
    grid_w = max(1, round(width * scale))
    grid_h = max(1, round(height * scale))
    sample = image
    if grid_w != width or grid_h != height:
        sample = image.scaled(grid_w, grid_h)
    grid: list[list[int]] = []
    for y in range(sample.height()):
        row = []
        for x in range(sample.width()):
            color = sample.pixelColor(x, y)
            row.append((color.red() * 3 + color.green() * 4 + color.blue()) // 8)
        grid.append(row)
    return grid


def _jump_title(target: JumpTarget) -> str:
    labels = {
        "figure": "圖",
        "table": "表",
        "citation": "文獻",
        "section": "章節",
        "equation": "公式",
    }
    return f"{labels.get(target.kind, '參照')} {target.label}"


# Highlighter palette shared with the markdown annotation layer.
PALETTE: list[tuple[str, str]] = [
    ("#ffd54f", "黃"),
    ("#a5d6a7", "綠"),
    ("#90caf9", "藍"),
    ("#f48fb1", "粉"),
    ("#ce93d8", "紫"),
]


# QPdfDocument reports page text with CRLF between lines.
_LINE_BREAKS = "\r\n"


def _is_word_char(ch: str) -> bool:
    """Whether *ch* continues a word for double-click selection.

    ``str.isalnum()`` is True for CJK, so a run of Chinese characters selects
    as one unit rather than a single glyph — which is what readers expect.
    """
    return ch.isalnum() or ch == "_"


def extract_outline(path, password: str = "") -> list[tuple[int, str, int]]:
    """Return [(level, title, page0), ...] from a PDF's bookmarks.

    Pure function (no Qt) so it is testable without constructing a widget.
    *password* unlocks an encrypted PDF before its bookmarks can be read; pass
    the password the viewer already accepted (empty string for normal files).
    Encrypted PDFs raise from ``get_toc`` until authenticated, so an empty or
    wrong password degrades to an empty outline rather than crashing.
    """
    mupdf = _pymupdf()
    if mupdf is None or not path:
        return []
    try:
        with mupdf.open(str(path)) as doc:
            if doc.needs_pass and not doc.authenticate(password or ""):
                return []
            toc = doc.get_toc()  # [[level, title, page1based], ...]
    except Exception:
        return []
    return [
        (max(1, int(level)), str(title), max(0, int(page) - 1))
        for level, title, page in toc
    ]


class _PdfOutlineTask(QRunnable):
    """Extract a PDF outline away from the GUI thread.

    ``report(generation, path, entries)`` is the view's ``WorkerRelay.emit``:
    the task owns no Qt object for its pool thread to release, and a result
    arriving after the view is destroyed is dropped.
    """

    def __init__(self, generation: int, path: Path, password: str, report):
        super().__init__()
        self.generation = generation
        self.path = path
        self.password = password
        self.report = report
        self.cancel = Event()

    def run(self):
        entries = [] if self.cancel.is_set() else extract_outline(self.path, self.password)
        self.report(self.generation, self.path, entries)


class _PdfEmbeddedAnnotationsTask(QRunnable):
    """Extract Adobe-style embedded PDF annotations away from the GUI thread.

    Mirrors ``_PdfOutlineTask``: same generation-token + path-identity guard
    pattern so a result for a file the user has since navigated away from is
    discarded rather than populating the wrong document's panel, and the same
    relay ``report`` so the task owns no Qt object.
    """

    def __init__(self, generation: int, path: Path, password: str, report):
        super().__init__()
        # Auto-deleted like the outline task: QThreadPool.start() keeps the
        # Python object alive until run() has returned, then releases it. With
        # autoDelete off, PySide never releases it and every request leaked.
        self.generation = generation
        self.path = path
        self.password = password
        self.report = report
        self.cancel = Event()

    def run(self):
        entries = ([] if self.cancel.is_set()
                   else extract_embedded_annotations(self.path, self.password))
        self.report(self.generation, self.path, entries)


class _PdfJumpScanTask(QRunnable):
    """Index figure, table, citation, and section targets off the GUI thread.

    The task keeps only ``report`` (``WorkerRelay.emit``) and plain values.
    A nested ``QRunnable`` that closes over the relay has left other pool
    jobs alive after ``run()`` returned.
    """

    def __init__(self, generation: int, path: Path, password: str, cancel: Event, report):
        super().__init__()
        self.generation = generation
        self.path = path
        self.password = password
        self.cancel = cancel
        self.report = report

    def run(self):
        targets = (
            {}
            if self.cancel.is_set()
            else scan_document_targets(self.path, self.password, self.cancel)
        )
        self.report("targets", self.generation, self.path, targets)


class _PdfJumpWordsTask(QRunnable):
    """Extract one page's words for smart-jump hit testing off the GUI thread."""

    def __init__(
        self, generation: int, path: Path, password: str, page: int, cancel: Event, report
    ):
        super().__init__()
        self.generation = generation
        self.path = path
        self.password = password
        self.page = page
        self.cancel = cancel
        self.report = report

    def run(self):
        words = (
            []
            if self.cancel.is_set()
            else page_words(self.path, self.page, self.password)
        )
        self.report("hits", self.generation, self.page, words)


class _PdfJumpPreviewTask(QRunnable):
    """Render the smart-jump preview band off the GUI thread."""

    def __init__(
        self,
        generation: int,
        path: Path,
        password: str,
        page: int,
        y: float,
        title: str,
        anchor: QPoint,
        report,
    ):
        super().__init__()
        self.generation = generation
        self.path = path
        self.password = password
        self.page = page
        self.y = y
        self.title = title
        self.anchor = QPoint(anchor)
        self.report = report

    def run(self):
        png = render_target_png(self.path, self.page, self.y, password=self.password)
        self.report("preview", self.generation, png, self.title, self.anchor)


class _PdfNightRecolorTask(QRunnable):
    """Recolor one rendered page for preserve-image night modes off the GUI thread."""

    def __init__(self, token, image: QImage, mode: str, report):
        super().__init__()
        self.token = token
        self.image = image
        self.mode = mode
        self.report = report

    def run(self):
        self.report(self.token, recolor_image(self.image, self.mode))


class PdfView(QAbstractScrollArea):
    page_changed = Signal(int)          # 0-based current page
    search_count_changed = Signal(int)  # number of matches
    selection_changed = Signal(bool)    # True when a non-empty selection exists
    highlight_requested = Signal(object)  # {page, rects:[(x,y,w,h)], text, color}
    highlight_delete_requested = Signal(str)
    outline_ready = Signal(int, object, object)  # generation, path, entries
    embedded_annotations_ready = Signal(int, object, object)  # generation, path, entries
    embedded_annotation_selected = Signal(object)  # EmbeddedAnnotation clicked on page
    annotation_reply_requested = Signal(object, str)   # parent entry, reply text
    annotation_edit_requested = Signal(object, str)    # entry, new text
    annotation_delete_requested = Signal(object)       # entry
    zoom_changed = Signal(float)  # user-initiated wheel zoom
    translate_requested = Signal(str)  # selected text to translate
    find_requested = Signal()
    page_note_requested = Signal(int)  # page under the context menu, 0-based
    status_message = Signal(str)
    pen_mode_changed = Signal(bool)
    # Emitted after the requested reading page's pixels were actually drawn.
    first_raster_painted = Signal(int, object, int, bool)

    PAGE_MARGIN = 12   # gutter around the page column (px)
    PAGE_SPACING = 12  # gap between pages (px)
    _CACHE_BUDGET_BYTES = 192 * 1024 * 1024
    _PREVIEW_BUDGET_BYTES = 32 * 1024 * 1024
    _GEOMETRY_BATCH_MS = 5
    _GEOMETRY_BATCH_PAGES = 64
    _GEOMETRY_EAGER_PAGES = 128
    _LAYOUT_SNAPSHOTS = 4
    _RENDER_IDLE_MS = 120
    _RENDER_DISPATCH_MS = 0
    _TILE_SIZE = 512  # physical pixels
    _TILE_DIMENSION_LIMIT = 4096
    _TILE_BYTE_LIMIT = 32 * 1024 * 1024
    _PREVIEW_MAX_DIMENSION = 2048  # physical pixels
    _WHEEL_ZOOM_STEP = 1.1
    _WHEEL_MIN_ZOOM = 0.5
    _WHEEL_MAX_ZOOM = 3.0
    _WHEEL_FRAME_MS = 16
    _REUSABLE_DOCUMENTS = 2
    # Admission accounting uses source bytes + 2 KiB/page; native PDFium RSS
    # is opaque. The count cap remains a hard bound on retained documents.
    _DOCUMENT_REUSE_BUDGET_BYTES = 32 * 1024 * 1024

    def __init__(self, parent=None):
        super().__init__(parent)
        self._doc = QPdfDocument(self)
        self._doc.statusChanged.connect(self._on_status)
        self._document_sessions: OrderedDict[tuple, tuple[QPdfDocument, str, int]] = OrderedDict()

        self._search = QPdfSearchModel(self)
        self._search.setDocument(self._doc)
        self._search.countChanged.connect(self._on_search_count)

        self._path: Path | None = None
        self._geometry_signature = None
        self._theme: Theme = LIGHT
        self._password = ""      # open-password accepted for the current file
        self._locked = False     # encrypted file left unopened (needs password)
        self._load_failed = False  # last load failed (locked, corrupt, missing)
        # Overridable so tests can unlock without a modal dialog. Called as
        # ``(file_name, attempt_index) -> str | None``; None means cancel.
        self._password_prompt = self._default_password_prompt

        # PyMuPDF must reopen the file to extract bookmarks. Submit that work
        # only after visible PDF content has painted, and keep it off the GUI
        # thread. Generation/path checks discard late results after a tab switch
        # or reload, including the same path loaded again.
        self._load_generation = 0
        self._first_painted_generation = -1
        self._outline_requested_generation = -1
        self._outline_tasks: dict[int, _PdfOutlineTask] = {}
        # Both readers report through relays this view owns, never through a
        # signals object of their own that a pool thread would release.
        self._outline_relay = WorkerRelay(self, self._on_outline_finished)
        self._embedded_annotations_relay = WorkerRelay(
            self, self._on_embedded_annotations_finished)
        from . import background_jobs

        self._outline_pool = background_jobs.pool()
        self._outline_submit_generation = -1
        self._outline_submit_timer = QTimer(self)
        self._outline_submit_timer.setSingleShot(True)
        self._outline_submit_timer.timeout.connect(self._submit_painted_outline)

        self._embedded_annotations_requested_generation = -1
        self._embedded_annotations_tasks: dict[int, _PdfEmbeddedAnnotationsTask] = {}
        # Global pool, like the outline reader: a view-owned QThreadPool would
        # block in its destructor (waitForDone) while a scan is in flight,
        # stalling window close. Stale results are discarded by the
        # generation/path guard instead. Kept as a separate attribute so tests
        # can swap it independently of ``_outline_pool``.
        self._embedded_annotations_pool = background_jobs.pool()
        # One extra deferral beyond the outline's own ``_outline_submit_timer``
        # tick: starting a second real background thread in the very same
        # call as the outline's dispatch was observed, under real (unmocked)
        # thread-pool execution, to occasionally destabilize QPdfDocument's
        # password-detection timing for a PDF opened immediately afterwards.
        # Requiring one more event-loop turn keeps this request from ever
        # starting inside the same synchronous call stack as the outline's.
        self._embedded_annotations_submit_timer = QTimer(self)
        self._embedded_annotations_submit_timer.setSingleShot(True)
        self._embedded_annotations_submit_timer.timeout.connect(
            self.request_embedded_annotations
        )

        # High-resolution wheels/touchpads can deliver many deltas per frame.
        # Coalesce them so layout, cache invalidation, and PDF rendering happen
        # at most once per short frame instead of once per input packet.
        self._pending_wheel_zoom: float | None = None
        self._pending_wheel_zoom_raw: float | None = None
        self._pending_wheel_anchor = None
        self._wheel_zoom_timer = QTimer(self)
        self._wheel_zoom_timer.setSingleShot(True)
        self._wheel_zoom_timer.setInterval(self._WHEEL_FRAME_MS)
        self._wheel_zoom_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._wheel_zoom_timer.timeout.connect(self._apply_pending_wheel_zoom)

        # --- layout state (content == scaled pixel space) ---
        self._page_sizes: list = []   # QSizeF per page, in points
        self._page_tops: list[int] = []
        self._page_lefts: list[int] = []
        self._page_pix: list[tuple[int, int]] = []
        self._content_w = 0
        self._content_h = 0
        self._layout_viewport_width = 0
        self._zoom_factor = 1.0
        self._scale = 1.0
        self._pending_page: int | None = None
        self._current_page = 0
        self._geometry_pending: set[int] = set()
        self._geometry_dirty: set[int] = set()
        self._layout_point_sizes: list[tuple[float, float]] = []
        self._layout_width_counts: Counter[float] = Counter()
        self._geometry_timer = QTimer(self)
        self._geometry_timer.setSingleShot(True)
        self._geometry_timer.timeout.connect(self._complete_geometry_batch)
        self._geometry_scale_width: float | None = None
        # Warm A→B→A returns reuse a finished layout instead of rebuilding
        # 3,000 QSizeF values and walking every page on the GUI thread.
        self._layout_snapshots: OrderedDict[tuple, dict] = OrderedDict()
        self._resize_layout_timer = QTimer(self)
        self._resize_layout_timer.setSingleShot(True)
        self._resize_layout_timer.setInterval(16)
        self._resize_layout_timer.timeout.connect(self._finish_resize_layout)
        self._resize_anchor: tuple[int, float, float] | None = None
        self._readable_page = 0
        self._readable_generation = -1
        self._reused_preview_pages: set[int] = set()

        # --- selection ---
        self._dragging = False
        self._sel_page = -1
        self._sel_start: QPointF | None = None
        self._selection = None  # QPdfSelection
        self._text_bounds: dict[int, QRectF | None] = {}
        # Page text, indexed the same way QPdfSelection reports its indices
        # (verified), so word/line expansion can be done on the string.
        self._page_texts: dict[int, str] = {}
        # Qt has no triple-click event; remember the last double-click so the
        # press that follows it can be recognised as one.
        self._click_clock = QElapsedTimer()
        self._click_clock.start()
        self._last_dbl_ms: int | None = None
        self._last_dbl_pos = QPoint()

        # Hand panning is independent of text selection. Temporary gestures
        # restore the chosen tool after release, focus loss, or a tab switch.
        self._hand_mode = False
        self._space_pan = False
        self._pan_button = Qt.MouseButton.NoButton
        self._pan_start = QPointF()
        self._pan_scroll = QPoint()
        self._pan_moved = False
        self._snapshot_mode = False
        self._snapshot_start: QPoint | None = None
        self._snapshot_band = QRubberBand(QRubberBand.Shape.Rectangle, self.viewport())

        # --- embedded (Acrobat-authored) annotations, drawn by this view ---
        # The raster arrives without PDFium's annotation layer on purpose (see
        # PdfRenderScheduler.request), so these are painted as an overlay.
        self._embedded_annotations: list = []
        self._embedded_replies: dict[int, list] = {}
        self._flash_annotation_xref: int | None = None
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.setInterval(1600)
        self._flash_timer.timeout.connect(self._clear_annotation_flash)
        # One non-modal card at a time, stacked on the viewport so the reader
        # can see the marked text and the comment together.
        self._annotation_author = ""
        self._annotation_write_blocked = ""
        # Where the reader dragged a card, as an offset from its annotation in
        # page points, so the card returns to the same spot at any zoom.
        self._card_offsets: dict[int, tuple[float, float]] = {}
        self._annotation_card = self._new_card()
        # Acrobat shows a /Popup whose /Open is true as soon as the file is
        # opened; those cards live alongside the click-opened one. Dismissing
        # one is remembered for the session so it does not pop back on scroll.
        self._auto_cards: dict[int, PdfAnnotationCard] = {}
        self._popup_dismissed: set[int] = set()
        # Leader lines are painted on the viewport, not inside the card, so a
        # card that moves leaves the old line behind unless the pixels it used
        # are explicitly repainted. This is the region last painted.
        self._leader_dirty_rect = QRect()

        # --- highlighter ---
        self._highlights: list = []  # PdfHighlight (drawing copy; window owns truth)
        self._highlights_by_page: dict[int, list] = {}
        self._pen_mode = False
        self._pen_color = DEFAULT_COLOR

        # --- search results: list of (page, [QRectF, ...]) per match ---
        self._search_results: list = []
        self._search_hits_by_page: dict[int, list] = {}
        self._search_index = -1

        # Rendering is two-stage: paint the closest cached page immediately,
        # then replace it with exact full-page or visible-tile images produced
        # off the GUI thread.  The byte-budgeted cache can later store texture
        # handles instead of QPixmaps when the compositor moves to RHI.
        self._cache = PdfRenderCache(self._CACHE_BUDGET_BYTES - self._PREVIEW_BUDGET_BYTES)
        self._document_previews = PdfRenderCache(self._PREVIEW_BUDGET_BYTES)
        self._render_scheduler = PdfRenderScheduler(
            self, max_inflight=2, reuse_documents=self._REUSABLE_DOCUMENTS,
            reuse_budget_bytes=self._DOCUMENT_REUSE_BUDGET_BYTES,
        )
        self._render_scheduler.rendered.connect(self._on_rendered_image)
        self._render_scheduler.capacity_available.connect(
            self._pump_render_queue
        )
        self._render_backend_ready = False
        self._layout_epoch = 0
        self._wanted_render_specs: list[PdfRenderSpec] = []
        self._wanted_render_keys: set = set()
        self._failed_render_keys: set = set()
        self._last_dpr100 = self._dpr100()
        self._render_idle_timer = QTimer(self)
        self._render_idle_timer.setSingleShot(True)
        self._render_idle_timer.setInterval(self._RENDER_IDLE_MS)
        self._render_idle_timer.timeout.connect(self._rebuild_render_queue)
        self._render_dispatch_timer = QTimer(self)
        self._render_dispatch_timer.setSingleShot(True)
        self._render_dispatch_timer.timeout.connect(
            self._rebuild_render_queue
        )

        self._bg = QColor(self._theme.surface_alt)
        self._install_reading_chrome()
        self.viewport().setMouseTracking(True)
        self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.verticalScrollBar().setSingleStep(40)
        self.horizontalScrollBar().setSingleStep(40)
        application = QApplication.instance()
        if application is not None:
            application.aboutToQuit.connect(self.shutdown_document_sessions)

    # ================= loading =================
    def load(self, path, *, restore_page: int = 0, force_reload: bool = False) -> bool:
        """Load *path*, prompting for a password when the PDF is encrypted.

        Returns True when the document opened; False when it is still locked —
        the user cancelled the prompt or the file could not be read.
        """
        path = Path(path)
        self._resize_layout_timer.stop()
        self._resize_anchor = None
        if self._geometry_pending and self._geometry_signature is not None:
            # Rapid tab switches may happen before the idle geometry batches.
            # Retain known sizes so revisiting does not reopen the same PDFium
            # page tree just to discover the reading page's dimensions again.
            pdf_metadata_cache.put_partial_sizes(
                self._geometry_signature, self._page_sizes, self._geometry_pending,
            )
        if not force_reload and path != self._path:
            self._remember_layout_snapshot()
        if force_reload or path == self._path:
            self.invalidate_cached_document(path)
        self._geometry_timer.stop()
        self._geometry_pending.clear()
        self._geometry_dirty.clear()
        self._geometry_scale_width = None
        self._readable_page = max(0, int(restore_page))
        self._reused_preview_pages.clear()
        # Preserve the final wheel delta when a reload or tab switch happens
        # before the short frame timer has fired.
        self.flush_pending_wheel_zoom()
        self._resize_layout_timer.stop()
        self._resize_anchor = None
        self._cancel_pointer_gesture()
        self._reset_render_pipeline(clear_cache=True)
        self._load_generation += 1
        for task in (*self._outline_tasks.values(), *self._embedded_annotations_tasks.values()):
            task.cancel.set()
        self._cancel_jump_work()
        self._outline_submit_timer.stop()
        self._outline_submit_generation = -1
        self._embedded_annotations_submit_timer.stop()
        self._jump_scan_timer.stop()
        # Reuse a previously-accepted password when reloading the same file, so a
        # reload (button / external change) of an unlocked PDF doesn't re-prompt.
        candidate = self._password if path == self._path else ""
        self._path = path
        self._geometry_signature = pdf_metadata_cache.signature(path)
        self._search_index = -1
        self._search_results = []
        self._search_hits_by_page = {}
        self._search.setSearchString("")
        self._clear_selection()
        self.selection_changed.emit(False)
        self._highlights = []
        self._highlights_by_page = {}
        self._popup_dismissed.clear()
        self._card_offsets.clear()
        self.set_embedded_annotations([])
        self._cache.clear()
        self._text_bounds.clear()
        self._page_texts.clear()
        self._password = ""
        self._locked = False
        self._load_failed = False
        # A page-restore request belongs to the file being loaded; never let a
        # previous (e.g. cancelled-encrypted) file's pending page leak into this
        # one and scroll it to the wrong page.
        self._pending_page = self._readable_page
        reused, cached_password = self._activate_document_session(self._geometry_signature)
        if reused:
            self._password = cached_password
            self._on_status(QPdfDocument.Status.Ready)
            err = QPdfDocument.Error.None_
        else:
            err = self._authenticate_and_load(candidate)
        if err == QPdfDocument.Error.None_:
            self._remember_document_session()
            self._render_backend_ready = self._render_scheduler.begin_document(
                self._load_generation,
                path,
                self._password,
            )
            self._restore_document_previews(self._readable_page)
            self._schedule_render_dispatch()
            return True
        # Failed to open. Distinguish "needs a password" (cancelled encrypted
        # file) from "cannot read" (corrupt / missing) so the placeholder and
        # the status message don't tell the user to enter a non-existent password.
        self._locked = err == QPdfDocument.Error.IncorrectPassword
        self._load_failed = True
        self._page_sizes = []
        self._relayout()
        self._on_document_reading_ready()
        self.viewport().update()
        return False

    def invalidate_cached_document(self, path) -> None:
        """Explicit reload/watcher/write invalidation, including same-stat files."""
        path = Path(path)
        normalized = pdf_metadata_cache.path_key(path)
        for key in list(self._document_sessions):
            if key[0] == normalized:
                document, _, _ = self._document_sessions.pop(key)
                if document is not self._doc:
                    document.close()
                    document.deleteLater()
        invalidate = getattr(self._render_scheduler, "invalidate_document", None)
        if invalidate is not None:
            invalidate(path)
        self._document_previews.invalidate_document(pdf_metadata_cache.path_key(path))
        pdf_metadata_cache.invalidate(path)
        self._drop_layout_snapshots(path)

    def _activate_document_session(self, signature) -> tuple[bool, str]:
        """Switch GUI-thread documents instead of closing/reloading warm PDFs."""
        previous = self._doc
        previous.statusChanged.disconnect(self._on_status)
        self._search.setDocument(None)
        cached = self._document_sessions.pop(signature, None) if signature is not None else None
        if cached is not None and cached[0].status() != QPdfDocument.Status.Ready:
            if cached[0] is not previous:
                cached[0].close()
                cached[0].deleteLater()
            cached = None
        # Changed signatures for the same pathname must not retain a stale
        # native document or keep its file handle alive unnecessarily.
        if signature is not None:
            for key in list(self._document_sessions):
                if key[0] == signature[0]:
                    document, _, _ = self._document_sessions.pop(key)
                    if document is not previous:
                        document.close()
                        document.deleteLater()
        if previous is not (cached[0] if cached else None) and not any(
            item[0] is previous for item in self._document_sessions.values()
        ):
            previous.close()
            previous.deleteLater()
        while len(self._document_sessions) >= self._REUSABLE_DOCUMENTS:
            _, (document, _, _) = self._document_sessions.popitem(last=False)
            document.close()
            document.deleteLater()
        self._doc = cached[0] if cached else QPdfDocument(self)
        self._doc.statusChanged.connect(self._on_status)
        self._search.setDocument(self._doc)
        return cached is not None, cached[1] if cached else ""

    def _remember_document_session(self) -> None:
        key = self._geometry_signature
        if key is None:
            return
        cost = int(key[2]) + self._doc.pageCount() * 2048
        if cost <= self._DOCUMENT_REUSE_BUDGET_BYTES:
            self._document_sessions[key] = (self._doc, self._password, cost)
        while self._document_sessions and (
            cost > self._DOCUMENT_REUSE_BUDGET_BYTES
            or sum(item[2] for item in self._document_sessions.values())
            > self._DOCUMENT_REUSE_BUDGET_BYTES
            or len(self._document_sessions) > self._REUSABLE_DOCUMENTS
        ):
            _, (document, _, _) = self._document_sessions.popitem(last=False)
            if document is not self._doc:
                document.close()
                document.deleteLater()

    def shutdown_document_sessions(self) -> None:
        """Close native document caches without waiting on raster worker threads."""
        for task in (*self._outline_tasks.values(), *self._embedded_annotations_tasks.values()):
            task.cancel.set()
        self._cancel_jump_work()
        self._geometry_timer.stop()
        self._resize_layout_timer.stop()
        self._resize_anchor = None
        self._render_dispatch_timer.stop()
        self._render_idle_timer.stop()
        self._outline_submit_timer.stop()
        self._embedded_annotations_submit_timer.stop()
        self._jump_scan_timer.stop()
        shutdown = getattr(self._render_scheduler, "shutdown", None)
        if shutdown is not None:
            shutdown()
        for document, _, _ in self._document_sessions.values():
            if document is not self._doc:
                document.close()
                document.deleteLater()
        self._document_sessions.clear()
        self._search.setDocument(None)
        self._doc.close()

    def closeEvent(self, event):
        self.shutdown_document_sessions()
        super().closeEvent(event)

    @staticmethod
    def _preview_options():
        # Theme and sidecar/embedded annotations are overlays, never in pixels;
        # PDF rotation is part of the source signature, with no UI rotation.
        return ("pdfium", 1, "white-page", "no-annotations", "source-rotation")

    def _restore_document_previews(self, page):
        for pixmap, byte_size, meta in self._document_previews.restore_previews(
            self._geometry_signature, self._preview_options(), page,
            self._load_generation, self._dpr100(),
        ):
            key = self._preview_render_key(page, meta.page_px, meta.dpr100)
            if self._cache.put(key, pixmap, byte_size, meta):
                self._reused_preview_pages.add(page)

    def _authenticate_and_load(self, candidate: str):
        """Load the document, looping a password prompt while it stays locked.

        Returns the final ``QPdfDocument.Error``: ``None_`` on success,
        ``IncorrectPassword`` when the user cancelled an encrypted file, or the
        underlying error code for a corrupt / missing file.
        """
        err = self._try_password(candidate)
        if err == QPdfDocument.Error.None_:
            self._password = candidate
            return err
        if err != QPdfDocument.Error.IncorrectPassword:
            return err  # missing / corrupt file — not a password problem
        name = self._path.name if self._path else ""
        attempt = 0
        while True:
            pwd = self._password_prompt(name, attempt)
            if pwd is None:
                return QPdfDocument.Error.IncorrectPassword  # cancelled -> locked
            err = self._try_password(pwd)
            if err == QPdfDocument.Error.None_:
                self._password = pwd
                return err
            if err != QPdfDocument.Error.IncorrectPassword:
                return err
            attempt += 1

    def _try_password(self, pwd: str):
        """Set *pwd* and (re)load the document; return the QPdfDocument error.

        Re-loading a document that is already ``Ready`` returns a spurious
        ``IncorrectPassword`` for encrypted files (Qt quirk), so close it first.
        Loading from the Null/Error state needs no close — that is the normal
        first-load and wrong-password-retry path.
        """
        if self._doc.status() == QPdfDocument.Status.Ready:
            self._doc.close()
        self._doc.setPassword(pwd or "")
        return self._doc.load(str(self._path))

    def _default_password_prompt(self, name: str, attempt: int) -> str | None:
        """Modal password prompt; returns the entered password or None to cancel."""
        if attempt == 0:
            prompt = f"「{name}」受密碼保護，請輸入開啟密碼："
        else:
            prompt = f"密碼錯誤，請重新輸入「{name}」的開啟密碼："
        pwd, ok = QInputDialog.getText(
            self, "需要密碼", prompt, QLineEdit.EchoMode.Password
        )
        return pwd if ok else None

    def is_locked(self) -> bool:
        """True when the current file is an encrypted PDF awaiting a password."""
        return self._locked

    def _on_status(self, status):
        sender = self.sender()
        if sender is not None and sender is not self._doc:
            # A parked or retired QPdfDocument must not relayout the file that
            # replaced it; session switches disconnect first, this is the
            # remaining lifetime guard if a late Ready signal still arrives.
            return
        if status != QPdfDocument.Status.Ready:
            return
        count = self._doc.pageCount()
        self._readable_page = min(self._readable_page, max(0, count - 1))
        key = getattr(self, "_geometry_signature", None)
        restored_layout = self._restore_layout_snapshot(count)
        if not restored_layout and self._adopt_snapshot_sizes(count):
            self._ensure_page_geometry(self._readable_page)
            if count > self._GEOMETRY_EAGER_PAGES and self._page_sizes:
                self._geometry_scale_width = (
                    self._geometry_scale_width or self._page_sizes[0].width()
                )
        elif not restored_layout:
            cached = pdf_metadata_cache.get_partial_sizes(key, count)
            if cached is not None:
                fallback = next((size for size in cached if size is not None), (595.0, 842.0))
                self._page_sizes = [QSizeF(*(size or fallback)) for size in cached]
                self._geometry_pending = {index for index, size in enumerate(cached) if size is None}
                self._ensure_page_geometry(self._readable_page)
                if count > self._GEOMETRY_EAGER_PAGES:
                    self._geometry_scale_width = self._page_sizes[0].width()
            elif count <= self._GEOMETRY_EAGER_PAGES:
                self._page_sizes = [self._doc.pagePointSize(i) for i in range(count)]
                if self._path and pdf_metadata_cache.signature(self._path) == key:
                    pdf_metadata_cache.put_sizes(key, self._page_sizes)
            else:
                # Keep QPdfDocument on the GUI thread. Start with the reading page
                # and neighbours, and yield between bounded geometry batches.
                first = self._doc.pagePointSize(self._readable_page)
                self._page_sizes = [QSizeF(first) for _ in range(count)]
                self._geometry_pending = set(range(count))
                self._ensure_page_geometry(self._readable_page)
                # A stable reference page gives the same fit scale on later returns
                # even when the saved reading page has a different paper size.
                self._page_sizes[0] = self._doc.pagePointSize(0)
                self._geometry_pending.discard(0)
                self._geometry_scale_width = self._page_sizes[0].width()
        self._cache.clear()
        self._text_bounds.clear()
        self._page_texts.clear()
        if restored_layout:
            if self._ensure_page_geometry(self._readable_page):
                self._apply_geometry_updates()
        else:
            self._relayout()
        if self._pending_page is not None:
            page = self._pending_page
            self._pending_page = None
            self.jump_to_page(page)
        self._current_page = self.current_page()
        self._on_document_reading_ready()
        self.viewport().update()

    def restore_page(self, page0: int) -> None:
        """Jump to *page0* now if loaded, otherwise once the document is ready."""
        page0 = max(0, int(page0))
        if self._readable_generation != self._load_generation:
            self._readable_page = min(page0, max(0, len(self._page_sizes) - 1))
        if self._doc.status() == QPdfDocument.Status.Ready and self._page_tops:
            self.jump_to_page(page0)
        else:
            self._pending_page = page0

    def _ensure_page_geometry(self, page):
        changed = False
        for index in range(max(0, page - 2), min(len(self._page_sizes), page + 4)):
            if index in self._geometry_pending:
                size = self._doc.pagePointSize(index)
                if size != self._page_sizes[index]:
                    self._geometry_dirty.add(index)
                    changed = True
                self._page_sizes[index] = size
                self._geometry_pending.discard(index)
        return changed

    def _complete_geometry_batch(self):
        if not self._geometry_pending or self._doc.status() != QPdfDocument.Status.Ready:
            return
        self._finish_resize_layout()
        page = self.current_page()
        old_scale = self._scale
        y_point = (self.verticalScrollBar().value() - self._page_tops[page]) / old_scale
        x_point = (self.horizontalScrollBar().value() - self._page_lefts[page]) / old_scale
        self._ensure_page_geometry(page)
        deadline = perf_counter() + self._GEOMETRY_BATCH_MS / 1000
        measured = 0
        while (
            self._geometry_pending
            and measured < self._GEOMETRY_BATCH_PAGES
            and perf_counter() < deadline
        ):
            index = self._geometry_pending.pop()
            size = self._doc.pagePointSize(index)
            if size != self._page_sizes[index]:
                self._geometry_dirty.add(index)
            self._page_sizes[index] = size
            measured += 1
        # Block transient scrollbar notifications while preserving page/point.
        vbar, hbar = self.verticalScrollBar(), self.horizontalScrollBar()
        old_v, old_h = vbar.blockSignals(True), hbar.blockSignals(True)
        self._apply_geometry_updates()
        vbar.setValue(round(self._page_tops[page] + y_point * self._scale))
        hbar.setValue(round(self._page_lefts[page] + x_point * self._scale))
        vbar.blockSignals(old_v)
        hbar.blockSignals(old_h)
        self._sync_auto_cards()
        self._reposition_annotation_card()
        self.viewport().update()
        self._schedule_render_dispatch()
        if self._geometry_pending:
            self._geometry_timer.start(16)
        elif self._path and pdf_metadata_cache.signature(self._path) == self._geometry_signature:
            pdf_metadata_cache.put_sizes(self._geometry_signature, self._page_sizes)

    # ================= layout =================
    def _relayout(self) -> None:
        self._layout_viewport_width = max(1, self.viewport().width())
        self._layout_epoch += 1
        self._wanted_render_specs.clear()
        self._wanted_render_keys.clear()
        self._failed_render_keys.clear()
        self._geometry_dirty.clear()
        if not self._page_sizes:
            self._layout_point_sizes = []
            self._layout_width_counts.clear()
            self._page_tops = []
            self._page_lefts = []
            self._page_pix = []
            self._content_w = self._content_h = 0
            self._update_scrollbars()
            return
        vpw = max(1, self.viewport().width())
        self._layout_point_sizes = [
            self._display_point_size(index) for index in range(len(self._page_sizes))
        ]
        self._layout_width_counts = Counter(width for width, _ in self._layout_point_sizes)
        max_w = max(self._layout_width_counts, default=1.0) or 1.0
        # Freezing fit width while progressively discovering wider pages avoids
        # repeated automatic zoom changes in mixed-paper-size documents.
        fit_width = self._geometry_scale_width or max_w
        if self._rotation or self._crop_margins:
            fit_width = max_w
        if self._dual_page:
            self._relayout_dual(vpw)
            return
        base = (vpw - 2 * self.PAGE_MARGIN) / fit_width
        self._scale = max(0.05, base) * self._zoom_factor
        scale = self._scale
        content_w = max(vpw, int(max_w * scale) + 2 * self.PAGE_MARGIN)
        tops, lefts, pix = [], [], []
        y = self.PAGE_MARGIN
        for width, height in self._layout_point_sizes:
            w = max(1, round(width * scale))
            h = max(1, round(height * scale))
            tops.append(y)
            lefts.append(max(self.PAGE_MARGIN, (content_w - w) // 2))
            pix.append((w, h))
            y += h + self.PAGE_SPACING
        self._page_tops = tops
        self._page_lefts = lefts
        self._page_pix = pix
        self._content_w = content_w
        self._content_h = y - self.PAGE_SPACING + self.PAGE_MARGIN
        self._update_scrollbars()
        # Zoom/resize moves the page under the cards; keep them attached.
        self._sync_auto_cards()
        self._reposition_annotation_card()

    def _remember_layout_snapshot(self) -> None:
        signature = self._geometry_signature
        if (
            signature is None
            or not self._page_sizes
            or len(self._page_tops) != len(self._page_sizes)
        ):
            return
        self._layout_snapshots[signature] = {
            # QSizeF entries are replaced, never mutated in place, so a shallow
            # list copy is enough to freeze the snapshot without rebuilding
            # 3,000 Qt objects on every warm tab switch.
            "page_sizes": list(self._page_sizes),
            "geometry_pending": set(self._geometry_pending),
            "geometry_scale_width": self._geometry_scale_width,
            "page_tops": list(self._page_tops),
            "page_lefts": list(self._page_lefts),
            "page_pix": list(self._page_pix),
            "layout_point_sizes": list(self._layout_point_sizes),
            "layout_width_counts": Counter(self._layout_width_counts),
            "content_w": self._content_w,
            "content_h": self._content_h,
            "scale": self._scale,
            "layout_viewport_width": self._layout_viewport_width,
            "zoom_factor": self._zoom_factor,
            "rotation": self._rotation,
            "dual_page": self._dual_page,
            "crop_margins": self._crop_margins,
        }
        self._layout_snapshots.move_to_end(signature)
        while len(self._layout_snapshots) > self._LAYOUT_SNAPSHOTS:
            self._layout_snapshots.popitem(last=False)

    def _drop_layout_snapshots(self, path) -> None:
        normalized = pdf_metadata_cache.path_key(Path(path))
        for key in list(self._layout_snapshots):
            if key[0] == normalized:
                self._layout_snapshots.pop(key, None)

    def _adopt_snapshot_sizes(self, count: int) -> bool:
        signature = self._geometry_signature
        snapshot = self._layout_snapshots.get(signature) if signature is not None else None
        if snapshot is None or len(snapshot["page_sizes"]) != count:
            return False
        self._layout_snapshots.move_to_end(signature)
        self._page_sizes = list(snapshot["page_sizes"])
        self._geometry_pending = set(snapshot["geometry_pending"])
        self._geometry_scale_width = snapshot["geometry_scale_width"]
        return True

    def _restore_layout_snapshot(self, count: int) -> bool:
        if not self._adopt_snapshot_sizes(count):
            return False
        snapshot = self._layout_snapshots[self._geometry_signature]
        viewport_width = max(1, self.viewport().width())
        if (
            snapshot["layout_viewport_width"] != viewport_width
            or snapshot["zoom_factor"] != self._zoom_factor
            or len(snapshot["page_tops"]) != count
            or snapshot.get("rotation", 0) != self._rotation
            or snapshot.get("dual_page", False) != self._dual_page
            or snapshot.get("crop_margins", False) != self._crop_margins
        ):
            return False
        self._page_tops = list(snapshot["page_tops"])
        self._page_lefts = list(snapshot["page_lefts"])
        self._page_pix = list(snapshot["page_pix"])
        self._layout_point_sizes = list(snapshot["layout_point_sizes"])
        self._layout_width_counts = Counter(snapshot["layout_width_counts"])
        self._content_w = snapshot["content_w"]
        self._content_h = snapshot["content_h"]
        self._scale = snapshot["scale"]
        self._layout_viewport_width = snapshot["layout_viewport_width"]
        self._layout_epoch += 1
        self._wanted_render_specs.clear()
        self._wanted_render_keys.clear()
        self._failed_render_keys.clear()
        self._geometry_dirty.clear()
        self._update_scrollbars()
        self._sync_auto_cards()
        self._reposition_annotation_card()
        return True

    def _apply_geometry_updates(self) -> None:
        """Update discovered pages without remeasuring every QSizeF per batch.

        The large-document fit scale stays fixed to its reference page. Pixel
        dimensions are recomputed only for changed pages; height deltas shift
        the retained suffix. A width histogram makes mixed paper sizes exact
        even when the widest provisional page is replaced by a smaller one.
        """
        if not self._geometry_dirty:
            return
        if self._dual_page:
            self._geometry_dirty.clear()
            self._relayout()
            return
        if (
            not self._geometry_scale_width
            or len(self._layout_point_sizes) != len(self._page_sizes)
            or self.viewport().width() != self._layout_viewport_width
        ):
            # Scrollbar visibility can resize the viewport before Qt delivers
            # its resize event. A frozen reference page does not freeze the
            # viewport-dependent scale; old pixels cannot be updated in place.
            self._relayout()
            return
        changed = sorted(self._geometry_dirty)
        self._geometry_dirty.clear()
        height_changes: dict[int, int] = {}
        for page in changed:
            previous_width, _ = self._layout_point_sizes[page]
            width, height = self._display_point_size(page)
            self._layout_point_sizes[page] = (width, height)
            self._layout_width_counts[previous_width] -= 1
            if not self._layout_width_counts[previous_width]:
                del self._layout_width_counts[previous_width]
            self._layout_width_counts[width] += 1
            old_height = self._page_pix[page][1]
            pixels = (max(1, round(width * self._scale)), max(1, round(height * self._scale)))
            self._page_pix[page] = pixels
            if pixels[1] != old_height:
                height_changes[page] = pixels[1] - old_height
        if height_changes:
            delta = 0
            for page in range(min(height_changes), len(self._page_tops)):
                self._page_tops[page] += delta
                delta += height_changes.get(page, 0)
            self._content_h += delta
        max_width = max(self._layout_width_counts, default=1.0) or 1.0
        content_width = max(
            self.viewport().width(), int(max_width * self._scale) + 2 * self.PAGE_MARGIN
        )
        recenter = range(len(self._page_pix)) if content_width != self._content_w else changed
        self._content_w = content_width
        for page in recenter:
            self._page_lefts[page] = max(
                self.PAGE_MARGIN, (content_width - self._page_pix[page][0]) // 2
            )
        self._layout_epoch += 1
        self._wanted_render_specs.clear()
        self._wanted_render_keys.clear()
        self._failed_render_keys.clear()
        self._update_scrollbars()
        self._sync_auto_cards()
        self._reposition_annotation_card()

    def _update_scrollbars(self) -> None:
        vp = self.viewport().size()
        vbar = self.verticalScrollBar()
        hbar = self.horizontalScrollBar()
        vbar.setRange(0, max(0, self._content_h - vp.height()))
        vbar.setPageStep(vp.height())
        hbar.setRange(0, max(0, self._content_w - vp.width()))
        hbar.setPageStep(vp.width())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_reading_controls()
        self._place_thumbnail_sidebar()
        if self.viewport().width() == self._layout_viewport_width:
            # A horizontal scrollbar appearing changes viewport height only;
            # all page positions and fit scale remain valid.
            self._update_scrollbars()
            self._schedule_render_dispatch()
            self.viewport().update()
            return
        if self._resize_anchor is None and self._page_tops:
            page = self.current_page()
            scale = self._scale or 1.0
            self._resize_anchor = (
                page,
                (self.verticalScrollBar().value() - self._page_tops[page]) / scale,
                (self.horizontalScrollBar().value() - self._page_lefts[page]) / scale,
            )
        if len(self._page_sizes) > self._GEOMETRY_EAGER_PAGES:
            if not self._resize_layout_timer.isActive():
                self._resize_layout_timer.start()
            return
        self._finish_resize_layout(force=True)

    def _finish_resize_layout(self, *, force: bool = False) -> None:
        if not force and self._resize_anchor is None and not self._resize_layout_timer.isActive():
            return
        self._resize_layout_timer.stop()
        anchor = self._resize_anchor
        self._resize_anchor = None
        self._relayout()
        if anchor is not None and anchor[0] < len(self._page_tops):
            page, y_point, x_point = anchor
            self.verticalScrollBar().setValue(round(self._page_tops[page] + y_point * self._scale))
            self.horizontalScrollBar().setValue(round(self._page_lefts[page] + x_point * self._scale))
        if self._cache:
            self._defer_exact_render()
        else:
            self._schedule_render_dispatch()
        self.viewport().update()

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        # The card is pinned to a spot on the page; once that spot moves the
        # card would point at nothing, so scrolling dismisses it.
        self.close_annotation_card()
        self._sync_auto_cards()
        self._schedule_render_dispatch()
        self.viewport().update()
        cur = self.current_page()
        if cur != self._current_page:
            self._current_page = cur
            self.page_changed.emit(cur)
        self._sync_thumbnail_page()

    def wheelEvent(self, event):
        if not (
            event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            super().wheelEvent(event)
            return

        delta = event.angleDelta().y()
        if delta == 0:
            delta = event.pixelDelta().y()
        if delta:
            base = (
                self._pending_wheel_zoom_raw
                if self._pending_wheel_zoom_raw is not None
                else self._zoom_factor
            )
            raw_target = base * (
                self._WHEEL_ZOOM_STEP ** (delta / 120.0)
            )
            target = max(
                self._WHEEL_MIN_ZOOM,
                min(self._WHEEL_MAX_ZOOM, raw_target),
            )
            if abs(target - self._zoom_factor) < 1e-6:
                # An outward gesture at a limit, or opposite deltas within the
                # same frame, has no visual work to do. Do not leave stale
                # pending state behind for a later file switch to flush.
                self._cancel_pending_wheel_zoom()
            else:
                self._pending_wheel_zoom = target
                # Keep the unclamped value within this frame so opposite wheel
                # packets cancel exactly even when the first one hit a limit.
                self._pending_wheel_zoom_raw = raw_target
                self._pending_wheel_anchor = event.position()
                if not self._wheel_zoom_timer.isActive():
                    self._wheel_zoom_timer.start()
        # Ctrl+wheel is reserved for zoom. Accept it even at a limit so the
        # same gesture never falls through and unexpectedly scrolls the page.
        event.accept()

    def _cancel_pending_wheel_zoom(self) -> None:
        self._wheel_zoom_timer.stop()
        self._pending_wheel_zoom = None
        self._pending_wheel_zoom_raw = None
        self._pending_wheel_anchor = None

    def flush_pending_wheel_zoom(self) -> None:
        """Apply the last coalesced wheel delta immediately, if one exists."""
        self._apply_pending_wheel_zoom()

    def _apply_pending_wheel_zoom(self) -> None:
        self._wheel_zoom_timer.stop()
        target = self._pending_wheel_zoom
        anchor = self._pending_wheel_anchor
        self._pending_wheel_zoom = None
        self._pending_wheel_zoom_raw = None
        self._pending_wheel_anchor = None
        if target is None or abs(target - self._zoom_factor) < 1e-6:
            return
        self.set_zoom_factor(target, anchor=anchor)
        self.zoom_changed.emit(self._zoom_factor)

    # ================= rendering =================
    def _dpr100(self) -> int:
        dpr = self.viewport().devicePixelRatioF() or 1.0
        return max(1, round(dpr * 100))

    def _reset_render_pipeline(self, *, clear_cache: bool) -> None:
        """Invalidate queued raster work without waiting for worker threads."""
        self._render_backend_ready = False
        self._render_idle_timer.stop()
        self._render_dispatch_timer.stop()
        self._wanted_render_specs.clear()
        self._wanted_render_keys.clear()
        self._failed_render_keys.clear()
        self._render_scheduler.invalidate()
        if clear_cache:
            self._cache.clear()

    def _schedule_render_dispatch(self) -> None:
        """Queue exact work soon when the viewport is at a stable scale."""
        if (
            not self._render_backend_ready
            or self._doc.status() != QPdfDocument.Status.Ready
            or not self._page_pix
            or self._render_idle_timer.isActive()
        ):
            return
        if not self._render_dispatch_timer.isActive():
            self._render_dispatch_timer.start(self._RENDER_DISPATCH_MS)

    def _defer_exact_render(self) -> None:
        """Keep old pixels as a preview until zoom/resize input becomes idle."""
        self._render_dispatch_timer.stop()
        self._wanted_render_specs.clear()
        self._wanted_render_keys.clear()
        self._failed_render_keys.clear()
        if (
            self._render_backend_ready
            and self._doc.status() == QPdfDocument.Status.Ready
            and self._page_pix
        ):
            self._render_idle_timer.start(self._RENDER_IDLE_MS)

    def _page_physical_size(
        self,
        page: int,
        dpr100: int | None = None,
    ) -> tuple[int, int]:
        dpr = (dpr100 or self._dpr100()) / 100.0
        if self._uses_display_transform(page):
            width, height = self._source_logical_size(page)
            page_px = max(1, round(width * dpr)), max(1, round(height * dpr))
            # Rotated or cropped pages paint from a whole-page raster. A tile
            # grid in display space would not line up with the source pixels.
            if self._uses_tiles(page_px):
                return self._preview_size(page_px)
            return page_px
        width, height = self._page_pix[page]
        return max(1, round(width * dpr)), max(1, round(height * dpr))

    def _page_render_key(
        self,
        page: int,
        page_px: tuple[int, int],
        dpr100: int,
    ):
        return (
            "page",
            self._load_generation,
            page,
            page_px[0],
            page_px[1],
            dpr100,
        )

    def _preview_render_key(
        self,
        page: int,
        page_px: tuple[int, int],
        dpr100: int,
    ):
        return (
            "preview",
            self._load_generation,
            page,
            page_px[0],
            page_px[1],
            dpr100,
        )

    def _tile_render_key(
        self,
        page: int,
        page_px: tuple[int, int],
        dpr100: int,
        content_rect: tuple[int, int, int, int],
    ):
        return (
            "tile",
            self._load_generation,
            page,
            page_px[0],
            page_px[1],
            dpr100,
            *content_rect,
        )

    def _uses_tiles(self, page_px: tuple[int, int]) -> bool:
        width, height = page_px
        return (
            max(width, height) > self._TILE_DIMENSION_LIMIT
            or width * height * 4 > self._TILE_BYTE_LIMIT
        )

    def _preview_size(self, page_px: tuple[int, int]) -> tuple[int, int]:
        width, height = page_px
        ratio = min(1.0, self._PREVIEW_MAX_DIMENSION / max(width, height))
        return max(1, round(width * ratio)), max(1, round(height * ratio))

    def _visible_pages(self) -> list[int]:
        if not self._page_tops:
            return []
        top = self.verticalScrollBar().value()
        bottom = top + self.viewport().height()
        start = max(0, bisect_right(self._page_tops, top) - 1)
        start = self._row_start(start)
        stop = bisect_left(self._page_tops, bottom)
        pages = [page for page in range(start, stop)
                 if self._page_tops[page] + self._page_pix[page][1] > top]
        if not pages:
            page = self.current_page()
            if 0 <= page < len(self._page_tops):
                pages.append(page)
        return pages

    def _tile_specs_for_page(
        self,
        page: int,
        page_px: tuple[int, int],
        dpr100: int,
    ) -> tuple[list[PdfRenderSpec], list[PdfRenderSpec]]:
        """Return visible tiles and a one-tile prefetch ring, center first."""
        page_left = self._page_lefts[page]
        page_top = self._page_tops[page]
        logical_w, logical_h = self._page_pix[page]
        physical_per_x = page_px[0] / max(1, logical_w)
        physical_per_y = page_px[1] / max(1, logical_h)
        view_left = self.horizontalScrollBar().value()
        view_top = self.verticalScrollBar().value()
        view_right = view_left + self.viewport().width()
        view_bottom = view_top + self.viewport().height()

        local_left = max(0.0, view_left - page_left)
        local_top = max(0.0, view_top - page_top)
        local_right = min(float(logical_w), view_right - page_left)
        local_bottom = min(float(logical_h), view_bottom - page_top)
        if local_right <= local_left or local_bottom <= local_top:
            return [], []

        physical_left = max(0, floor(local_left * physical_per_x))
        physical_top = max(0, floor(local_top * physical_per_y))
        physical_right = min(page_px[0], ceil(local_right * physical_per_x))
        physical_bottom = min(page_px[1], ceil(local_bottom * physical_per_y))
        tile = self._TILE_SIZE
        columns = ceil(page_px[0] / tile)
        rows = ceil(page_px[1] / tile)
        x0 = max(0, physical_left // tile)
        y0 = max(0, physical_top // tile)
        x1 = min(columns - 1, max(physical_left, physical_right - 1) // tile)
        y1 = min(rows - 1, max(physical_top, physical_bottom - 1) // tile)
        visible_cells = {
            (column, row)
            for row in range(y0, y1 + 1)
            for column in range(x0, x1 + 1)
        }
        ring_cells = set()
        for column, row in visible_cells:
            for near_x in range(max(0, column - 1), min(columns, column + 2)):
                for near_y in range(max(0, row - 1), min(rows, row + 2)):
                    if (near_x, near_y) not in visible_cells:
                        ring_cells.add((near_x, near_y))

        center_x = (
            view_left + self.viewport().width() / 2 - page_left
        ) * physical_per_x
        center_y = (
            view_top + self.viewport().height() / 2 - page_top
        ) * physical_per_y

        def distance(cell):
            column, row = cell
            tile_center_x = min(page_px[0], (column + 0.5) * tile)
            tile_center_y = min(page_px[1], (row + 0.5) * tile)
            return (tile_center_x - center_x) ** 2 + (tile_center_y - center_y) ** 2

        def make_spec(cell):
            column, row = cell
            x = column * tile
            y = row * tile
            rect = (
                x,
                y,
                min(tile, page_px[0] - x),
                min(tile, page_px[1] - y),
            )
            return PdfRenderSpec(
                self._tile_render_key(page, page_px, dpr100, rect),
                self._load_generation,
                self._layout_epoch,
                page,
                "tile",
                dpr100,
                page_px,
                rect,
            )

        visible = [make_spec(cell) for cell in sorted(visible_cells, key=distance)]
        # Bound speculative work; every currently visible tile remains wanted.
        prefetch = [
            make_spec(cell)
            for cell in sorted(ring_cells, key=distance)[:32]
        ]
        return visible, prefetch

    def _visible_render_specs(self) -> list[PdfRenderSpec]:
        dpr100 = self._dpr100()
        visible_pages = self._visible_pages()
        if not visible_pages:
            return []
        previews: list[PdfRenderSpec] = []
        visible_exact: list[PdfRenderSpec] = []
        prefetch: list[PdfRenderSpec] = []

        for page in visible_pages:
            page_px = self._page_physical_size(page, dpr100)
            if not self._uses_tiles(page_px):
                visible_exact.append(
                    PdfRenderSpec(
                        self._page_render_key(page, page_px, dpr100),
                        self._load_generation,
                        self._layout_epoch,
                        page,
                        "page",
                        dpr100,
                        page_px,
                    )
                )
                continue

            # A reduced whole-page image gives immediate visual continuity
            # while exact visible tiles arrive. Reuse any older whole-page
            # level before spending another render request on a preview.
            if self._cache.best_page_preview(
                self._load_generation, page, dpr100, page_px
            ) is None:
                preview_px = self._preview_size(page_px)
                previews.append(
                    PdfRenderSpec(
                        self._preview_render_key(page, preview_px, dpr100),
                        self._load_generation,
                        self._layout_epoch,
                        page,
                        "preview",
                        dpr100,
                        preview_px,
                    )
                )
            page_visible, page_prefetch = self._tile_specs_for_page(
                page, page_px, dpr100
            )
            visible_exact.extend(page_visible)
            prefetch.extend(page_prefetch)

        # Preload one neighbouring page after all pixels in the viewport.
        neighbours = set()
        for page in visible_pages:
            if page > 0:
                neighbours.add(page - 1)
            if page + 1 < len(self._page_pix):
                neighbours.add(page + 1)
        neighbours.difference_update(visible_pages)
        for page in sorted(neighbours):
            page_px = self._page_physical_size(page, dpr100)
            if self._uses_tiles(page_px):
                preview_px = self._preview_size(page_px)
                prefetch.append(
                    PdfRenderSpec(
                        self._preview_render_key(page, preview_px, dpr100),
                        self._load_generation,
                        self._layout_epoch,
                        page,
                        "preview",
                        dpr100,
                        preview_px,
                    )
                )
            else:
                prefetch.append(
                    PdfRenderSpec(
                        self._page_render_key(page, page_px, dpr100),
                        self._load_generation,
                        self._layout_epoch,
                        page,
                        "page",
                        dpr100,
                        page_px,
                    )
                )
        return previews + visible_exact + prefetch + self._thumbnail_render_specs(dpr100)

    def _rebuild_render_queue(self) -> None:
        self._render_dispatch_timer.stop()
        self._refresh_visible_crops()
        if (
            not self._render_backend_ready
            or self._doc.status() != QPdfDocument.Status.Ready
            or not self._page_pix
        ):
            return
        dpr100 = self._dpr100()
        if dpr100 != self._last_dpr100:
            self._last_dpr100 = dpr100
            self._layout_epoch += 1
            self._failed_render_keys.clear()

        desired = self._visible_render_specs()
        self._wanted_render_keys = {spec.key for spec in desired}
        self._wanted_render_specs = [
            spec
            for spec in desired
            if self._cache.get(spec.key) is None
            and not self._render_scheduler.is_pending(spec.generation, spec.key)
            and spec.key not in self._failed_render_keys
        ]
        self._pump_render_queue()

    def _pump_render_queue(self) -> None:
        generation = self._load_generation
        while (
            self._wanted_render_specs
            and self._render_scheduler.has_capacity(generation)
        ):
            spec = self._wanted_render_specs.pop(0)
            if (
                spec.generation != generation
                or spec.layout_epoch != self._layout_epoch
                or spec.key not in self._wanted_render_keys
                or self._cache.get(spec.key) is not None
                or self._render_scheduler.is_pending(generation, spec.key)
            ):
                continue
            if not self._render_scheduler.request(spec):
                self._failed_render_keys.add(spec.key)

    def _on_rendered_image(self, spec: PdfRenderSpec, image: QImage) -> None:
        if spec.generation != self._load_generation:
            return
        if spec.kind == "thumb":
            self._accept_thumbnail(spec, image)
            return
        if (
            spec.layout_epoch != self._layout_epoch
            or spec.dpr100 != self._dpr100()
            or spec.key not in self._wanted_render_keys
        ):
            # A stable-size resize can produce the same render key in a newer
            # epoch. The idle rebuild skipped it while Qt still owned the old
            # request, so rebuild again now that the slot is free.
            self._schedule_render_dispatch()
            return
        expected = (
            spec.content_rect[2:]
            if spec.content_rect is not None
            else spec.page_px
        )
        if (
            image.isNull()
            or image.width() != expected[0]
            or image.height() != expected[1]
        ):
            self._failed_render_keys.add(spec.key)
            return
        pixmap = QPixmap.fromImage(image)
        if pixmap.isNull():
            self._failed_render_keys.add(spec.key)
            return
        pixmap.setDevicePixelRatio(spec.dpr100 / 100.0)
        meta = PdfRenderMeta(
            spec.generation,
            spec.page,
            spec.kind,
            spec.dpr100,
            spec.page_px,
            spec.content_rect,
        )
        if self._cache.put(
            spec.key,
            pixmap,
            int(image.sizeInBytes()),
            meta,
        ):
            self._document_previews.remember_preview(
                self._geometry_signature, self._preview_options(), pixmap,
                int(image.sizeInBytes()), meta,
            )
            self._failed_render_keys.discard(spec.key)
            self._note_rendered_for_reading(spec, image)
            self.viewport().update()
        self._pump_render_queue()

    def _pixmap_for(self, page: int) -> QPixmap | None:
        """Return a cached whole-page raster; never render in paintEvent."""
        if not (0 <= page < len(self._page_pix)):
            return None
        dpr100 = self._dpr100()
        page_px = self._page_physical_size(page, dpr100)
        key = self._page_render_key(page, page_px, dpr100)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        preview = self._cache.best_page_preview(
            self._load_generation, page, dpr100, page_px
        )
        return preview[1] if preview is not None else None

    @staticmethod
    def _draw_cached_pixmap(
        painter: QPainter,
        target: QRectF,
        pixmap: QPixmap,
        *,
        smooth: bool,
    ) -> None:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, smooth)
        painter.drawPixmap(
            target,
            pixmap,
            # QPainter's source rectangle is expressed in physical pixmap
            # pixels even when the pixmap carries a devicePixelRatio.
            QRectF(0.0, 0.0, pixmap.width(), pixmap.height()),
        )

    def _paint_page_raster(
        self,
        painter: QPainter,
        page: int,
        sx: float,
        sy: float,
        logical_w: int,
        logical_h: int,
    ) -> bool:
        """Paint preview then exact tiles; return whether PDF pixels were drawn."""
        if self._uses_display_transform(page):
            return self._paint_transformed_raster(
                painter, page, sx, sy, logical_w, logical_h
            )
        page_target = QRectF(sx, sy, logical_w, logical_h)
        painter.fillRect(page_target, QColor("#ffffff"))
        dpr100 = self._dpr100()
        page_px = self._page_physical_size(page, dpr100)
        content_drawn = False

        exact_key = self._page_render_key(page, page_px, dpr100)
        exact = self._cache.get(exact_key)
        if exact is not None:
            self._draw_night_pixmap(
                painter, page_target, exact, exact_key, smooth=False
            )
            self._compose_night_if_needed(painter, exact_key, page_target)
            return True

        preview = self._cache.best_page_preview(
            self._load_generation, page, dpr100, page_px
        )
        preview_key = preview[0] if preview is not None else None
        if preview is not None:
            self._draw_night_pixmap(
                painter, page_target, preview[1], preview_key, smooth=True
            )
            content_drawn = True

        if self._uses_tiles(page_px):
            viewport_rect = QRectF(self.viewport().rect())
            for key, _value, meta in self._cache.items_for_page(
                self._load_generation, page, ("tile",)
            ):
                if meta.dpr100 != dpr100 or meta.page_px != page_px:
                    continue
                if meta.clip is None:
                    continue
                x, y, width, height = meta.clip
                logical_per_x = logical_w / page_px[0]
                logical_per_y = logical_h / page_px[1]
                target = QRectF(
                    sx + x * logical_per_x,
                    sy + y * logical_per_y,
                    width * logical_per_x,
                    height * logical_per_y,
                )
                if not target.intersects(viewport_rect):
                    continue
                pixmap = self._cache.get(key)
                if pixmap is None:
                    continue
                # PDFium returns transparent ARGB tiles. Clear the preview
                # beneath the exact tile so transparent or soft-masked pixels
                # composite once onto white instead of darkening twice.
                painter.fillRect(target, QColor("#ffffff"))
                self._draw_cached_pixmap(
                    painter, target, pixmap, smooth=False
                )
                content_drawn = True
        if content_drawn:
            night_key = exact_key if exact is not None else preview_key
            self._compose_night_if_needed(painter, night_key, page_target)
        return content_drawn

    def _page_rect_to_screen(self, page, x, y, w, h, ox, oy) -> QRectF:
        s = self._scale
        dx, dy, dw, dh = page_rect_to_display(self._frame(page), x, y, w, h)
        return QRectF(
            self._page_lefts[page] + dx * s - ox,
            self._page_tops[page] + dy * s - oy,
            dw * s,
            dh * s,
        )

    def paintEvent(self, event):
        painter = QPainter(self.viewport())
        painter.fillRect(self.viewport().rect(), self._bg)
        if not self._page_tops:
            self._paint_placeholder(painter)
            painter.end()
            return
        ox = self.horizontalScrollBar().value()
        oy = self.verticalScrollBar().value()
        vp_h = self.viewport().height()
        content_page_seen = False
        readable_seen = False
        start = max(0, bisect_right(self._page_tops, oy) - 1)
        start = self._row_start(start)
        stop = bisect_right(self._page_tops, oy + vp_h)
        for p in range(start, stop):
            top = self._page_tops[p]
            w, h = self._page_pix[p]
            sy = top - oy
            if sy + h < 0 or sy > vp_h:
                continue
            sx = self._page_lefts[p] - ox
            painted = self._paint_page_raster(painter, p, sx, sy, w, h)
            content_page_seen = painted or content_page_seen
            readable_seen = readable_seen or (painted and p == self._readable_page)
            self._paint_overlays(painter, p, ox, oy)
        self._paint_popup_leaders(painter)
        self._paint_reading_ruler(painter)
        painter.end()
        if readable_seen and self._readable_generation != self._load_generation:
            self._readable_generation = self._load_generation
            self.first_raster_painted.emit(
                self._load_generation, self._path, self._readable_page,
                self._readable_page in self._reused_preview_pages,
            )
            if self._geometry_pending:
                self._geometry_timer.start(16)
        self._schedule_render_dispatch()
        if (
            self._doc.status() == QPdfDocument.Status.Ready
            and content_page_seen
            and self._first_painted_generation != self._load_generation
        ):
            self._first_painted_generation = self._load_generation
            self._outline_submit_generation = self._load_generation
            # Queue submission so paintEvent returns before the worker can
            # contend for the GIL while PyMuPDF opens the file.
            self._outline_submit_timer.start(0)

    def _paint_placeholder(self, painter):
        """Draw a centered message for the empty canvas when a load failed."""
        name = self._path.name if self._path else "此檔案"
        if self._locked:
            text = f"🔒 「{name}」受密碼保護，尚未解鎖。\n重新開啟檔案可再次輸入密碼。"
        elif self._load_failed:
            text = f"⚠️ 無法開啟「{name}」。\n檔案可能已損毀或無法讀取。"
        else:
            return  # nothing loaded yet (initial empty state) — leave blank
        painter.setPen(QColor(self._theme.text_subtle))
        font = painter.font()
        font.setPointSize(max(11, font.pointSize() + 1))
        painter.setFont(font)
        painter.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter, text)

    def _screen_mapper(self, page: int, ox: int, oy: int):
        """A (x, y, w, h) -> QRectF projector for one page, in viewport px."""
        def to_screen(x, y, w, h):
            return self._page_rect_to_screen(page, x, y, w, h, ox, oy)
        return to_screen

    def _paint_overlays(self, painter, p, ox, oy):
        # Acrobat-authored annotations embedded in the file itself. Drawn first
        # so the app's own highlights/selection stay visually on top of them.
        if self._embedded_annotations:
            pdf_annotation_overlay.paint_embedded_annotations(
                painter,
                self._embedded_annotations,
                p,
                self._screen_mapper(p, ox, oy),
                self._scale,
                flash_xref=self._flash_annotation_xref,
                theme_text=self._theme.text,
            )
        # saved highlights
        for hl in self._highlights_by_page.get(p, ()):
            col = QColor(hl.color)
            col.setAlpha(95)
            for r in hl.rects:
                painter.fillRect(
                    self._page_rect_to_screen(p, r.x, r.y, r.w, r.h, ox, oy), col
                )
        # search hits
        page_hits = self._search_hits_by_page.get(p)
        if page_hits:
            normal = QColor("#ff9632")
            normal.setAlpha(110)
            current = QColor("#ffd200")
            current.setAlpha(160)
            for i, rects in page_hits:
                col = current if i == self._search_index else normal
                for r in rects:
                    painter.fillRect(
                        self._page_rect_to_screen(
                            p, r.x(), r.y(), r.width(), r.height(), ox, oy
                        ),
                        col,
                    )
        # live selection
        if (
            self._selection is not None
            and self._sel_page == p
            and self._selection.isValid()
        ):
            col = QColor(self._pen_color if self._pen_mode else "#3573e6")
            col.setAlpha(80)
            for poly in self._selection.bounds():
                br = poly.boundingRect()
                painter.fillRect(
                    self._page_rect_to_screen(
                        p, br.x(), br.y(), br.width(), br.height(), ox, oy
                    ),
                    col,
                )

    # ================= coordinate mapping =================
    def _point_on_page(self, page: int, pos) -> QPointF:
        """Map a viewport pixel to *page*'s point space (no band check)."""
        ox = self.horizontalScrollBar().value()
        oy = self.verticalScrollBar().value()
        s = self._scale or 1.0
        dx = (pos.x() + ox - self._page_lefts[page]) / s
        dy = (pos.y() + oy - self._page_tops[page]) / s
        px, py = display_point_to_page(self._frame(page), dx, dy)
        return QPointF(px, py)

    def _pos_to_page(self, pos):
        """Return (page, QPointF) for a viewport pixel inside a page, else (None, None)."""
        oy = self.verticalScrollBar().value()
        cy = pos.y() + oy
        p = bisect_right(self._page_tops, cy) - 1
        if p >= 0:
            start = self._row_start(p)
            end = start
            while end + 1 < len(self._page_tops) and self._page_tops[end + 1] == self._page_tops[start]:
                end += 1
            if start == end:
                top = self._page_tops[p]
                h = self._page_pix[p][1]
                if top <= cy <= top + h:
                    return p, self._point_on_page(p, pos)
            else:
                cx = pos.x() + self.horizontalScrollBar().value()
                for page in range(start, end + 1):
                    top = self._page_tops[page]
                    height = self._page_pix[page][1]
                    left = self._page_lefts[page]
                    width = self._page_pix[page][0]
                    if top <= cy <= top + height and left <= cx <= left + width:
                        return page, self._point_on_page(page, pos)
        return None, None

    def _text_bounds_for(self, page: int):
        if page in self._text_bounds:
            return self._text_bounds[page]
        try:
            br = self._doc.getAllText(page).boundingRectangle()
        except Exception:
            br = None
        if br is not None and br.width() <= 0:
            br = None
        self._text_bounds[page] = br
        return br

    def _clamp_point(self, page: int, pt: QPointF) -> QPointF:
        s = self._page_sizes[page]
        return QPointF(
            min(max(pt.x(), 0.0), s.width()),
            min(max(pt.y(), 0.0), s.height()),
        )

    def _clamp_end(self, page: int, pt: QPointF) -> QPointF:
        # getSelection returns an empty selection when the end point lands well
        # past the last glyph; clamp into the text bounds to avoid that.
        pt = self._clamp_point(page, pt)
        tb = self._text_bounds_for(page)
        if tb is not None:
            x = min(max(pt.x(), tb.left()), tb.right())
            y = min(max(pt.y(), tb.top() - 2), tb.bottom() + 2)
            return QPointF(x, y)
        return pt

    # ================= word / line selection =================
    def _page_text(self, page: int) -> str:
        """Full text of *page*; indices line up with QPdfSelection indices."""
        if page in self._page_texts:
            return self._page_texts[page]
        try:
            text = self._doc.getAllText(page).text()
        except Exception:
            text = ""
        self._page_texts[page] = text
        return text

    def _index_at(self, page: int, pt: QPointF) -> int | None:
        """Index into :meth:`_page_text` of the glyph under *pt*, or None.

        A zero-width selection yields nothing, so probe a widening span until
        one of them lands on a character.
        """
        for dx in (1.0, 2.5, 5.0):
            sel = self._doc.getSelection(
                page,
                QPointF(pt.x() - dx, pt.y()),
                QPointF(pt.x() + dx, pt.y()),
            )
            if sel.isValid() and sel.text():
                index = sel.startIndex()
                if index >= 0:
                    return index
        return None

    def _select_range(self, page: int, start: int, end: int) -> bool:
        """Select the half-open range [start, end) of the page text."""
        if end <= start:
            return False
        sel = self._doc.getSelectionAtIndex(page, start, end - start)
        if not sel.isValid() or not sel.text().strip():
            return False
        self._sel_page = page
        self._selection = sel
        # Drop the drag anchor so the mouse-move that follows the click cannot
        # collapse this selection back to a caret.
        self._sel_start = None
        self._dragging = False
        return True

    def select_word_at(self, page: int, pt: QPointF) -> bool:
        """Grow the click into the surrounding word. Returns True if it took."""
        text = self._page_text(page)
        index = self._index_at(page, pt)
        if not text or index is None or index >= len(text):
            return False
        if not _is_word_char(text[index]):
            return False
        start = index
        while start > 0 and _is_word_char(text[start - 1]):
            start -= 1
        end = index + 1
        while end < len(text) and _is_word_char(text[end]):
            end += 1
        return self._select_range(page, start, end)

    def select_line_at(self, page: int, pt: QPointF) -> bool:
        """Grow the click into the whole line it sits on."""
        text = self._page_text(page)
        index = self._index_at(page, pt)
        if not text or index is None or index >= len(text):
            return False
        if text[index] in _LINE_BREAKS:
            return False
        start = index
        while start > 0 and text[start - 1] not in _LINE_BREAKS:
            start -= 1
        end = index
        while end < len(text) and text[end] not in _LINE_BREAKS:
            end += 1
        return self._select_range(page, start, end)

    def _is_triple_click(self, pos: QPoint) -> bool:
        """A press shortly after (and on top of) a double-click is a triple."""
        if self._last_dbl_ms is None:
            return False
        elapsed = self._click_clock.elapsed() - self._last_dbl_ms
        if elapsed > QApplication.doubleClickInterval():
            return False
        return (pos - self._last_dbl_pos).manhattanLength() <= 6

    # ================= mouse / selection =================
    def hand_mode(self) -> bool:
        return self._hand_mode

    def set_hand_mode(self, on: bool) -> None:
        self._cancel_pointer_gesture()
        self.set_pen_mode(False)
        self._hand_mode = bool(on)
        self._last_dbl_ms = None
        self._update_pointer_cursor()

    def _update_pointer_cursor(self) -> None:
        if self._pan_button != Qt.MouseButton.NoButton:
            cursor = Qt.CursorShape.ClosedHandCursor
        elif self._space_pan or self._hand_mode and not self._snapshot_mode:
            cursor = Qt.CursorShape.OpenHandCursor
        elif self._snapshot_mode or self._pen_mode:
            cursor = Qt.CursorShape.CrossCursor
        else:
            cursor = Qt.CursorShape.IBeamCursor
        self.viewport().setCursor(cursor)

    def _cancel_pointer_gesture(self) -> None:
        self._pan_button = Qt.MouseButton.NoButton
        self._space_pan = False
        self._dragging = False
        self._sel_start = None
        self._snapshot_mode = False
        self._snapshot_start = None
        self._snapshot_band.hide()
        self._update_pointer_cursor()

    def focusOutEvent(self, event):
        self._cancel_pointer_gesture()
        super().focusOutEvent(event)

    def hideEvent(self, event):
        self._cancel_pointer_gesture()
        super().hideEvent(event)

    def _open_annotation_at(self, pos: QPoint) -> bool:
        hit = self.embedded_annotation_at(pos)
        if hit is None:
            return False
        self._clear_selection()
        self.selection_changed.emit(False)
        target = hit if hit.in_reply_to is None else self._parent_annotation(hit)
        self.show_annotation_card(target)
        self.flash_embedded_annotation(target.xref)
        self.embedded_annotation_selected.emit(target)
        return True

    def mousePressEvent(self, event):
        button = event.button()
        if self._page_sizes and (
            button == Qt.MouseButton.MiddleButton
            or button == Qt.MouseButton.LeftButton
            and (self._space_pan or self._hand_mode and not self._snapshot_mode)
        ):
            self.setFocus()
            self._dragging = False
            self._sel_start = None
            self._last_dbl_ms = None
            self._pan_button = button
            self._pan_start = event.position()
            self._pan_scroll = QPoint(
                self.horizontalScrollBar().value(), self.verticalScrollBar().value()
            )
            self._pan_moved = False
            self._update_pointer_cursor()
            event.accept()
            return
        if button == Qt.MouseButton.LeftButton and self._snapshot_mode:
            self.setFocus()
            self._snapshot_start = event.position().toPoint()
            self._snapshot_band.setGeometry(QRect(self._snapshot_start, QSize()))
            self._snapshot_band.show()
            event.accept()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self.setFocus()
        pos = event.position().toPoint()
        if self._jump_preview.isVisible() and not self._jump_preview.geometry().contains(pos):
            self._jump_preview.dismiss()
        if self._handle_smart_jump_click(event, pos):
            return
        if self._is_triple_click(pos):
            page, pt = self._pos_to_page(pos)
            if page is not None and self.select_line_at(
                page, self._clamp_point(page, pt)
            ):
                # Consume it, so a fourth click starts a fresh drag.
                self._last_dbl_ms = None
                self.selection_changed.emit(True)
                self.viewport().update()
                return
        # A click on an embedded annotation opens its card; it must not also
        # start a text selection under the card that just appeared.
        if self._open_annotation_at(pos):
            return
        self.close_annotation_card()
        page, pt = self._pos_to_page(pos)
        if page is None:
            self._clear_selection()
            self.selection_changed.emit(False)
            self.viewport().update()
            return
        self._dragging = True
        self._sel_page = page
        self._sel_start = self._clamp_point(page, pt)
        self._selection = None
        self.viewport().update()

    def mouseMoveEvent(self, event):
        self._track_reading_pointer(event)
        if self._pan_button != Qt.MouseButton.NoButton:
            if not event.buttons() & self._pan_button:
                self._cancel_pointer_gesture()
                return
            delta = event.position() - self._pan_start
            self._pan_moved |= delta.manhattanLength() >= QApplication.startDragDistance()
            self.horizontalScrollBar().setValue(self._pan_scroll.x() - round(delta.x()))
            self.verticalScrollBar().setValue(self._pan_scroll.y() - round(delta.y()))
            event.accept()
            return
        if self._snapshot_start is not None:
            rect = QRect(self._snapshot_start, event.position().toPoint()).normalized()
            self._snapshot_band.setGeometry(rect.intersected(self.viewport().rect()))
            event.accept()
            return
        if not self._dragging or self._sel_page < 0 or self._sel_start is None:
            super().mouseMoveEvent(event)
            return
        end = self._clamp_end(self._sel_page, self._point_on_page(self._sel_page, event.position().toPoint()))
        sel = self._doc.getSelection(self._sel_page, self._sel_start, end)
        if sel.isValid():
            self._selection = sel
        self.viewport().update()

    def mouseDoubleClickEvent(self, event):
        if self._hand_mode or self._space_pan or self._snapshot_mode:
            self.mousePressEvent(event)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseDoubleClickEvent(event)
            return
        pos = event.position().toPoint()
        page, pt = self._pos_to_page(pos)
        if page is not None and self.select_word_at(page, self._clamp_point(page, pt)):
            self._last_dbl_ms = self._click_clock.elapsed()
            self._last_dbl_pos = pos
            self.selection_changed.emit(True)
            self.viewport().update()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event):
        if self._pan_button != Qt.MouseButton.NoButton:
            if event.button() == self._pan_button:
                open_annotation = (
                    self._hand_mode and not self._space_pan and not self._pan_moved
                    and event.button() == Qt.MouseButton.LeftButton
                    and (event.position() - self._pan_start).manhattanLength()
                    < QApplication.startDragDistance()
                )
                self._pan_button = Qt.MouseButton.NoButton
                self._update_pointer_cursor()
                if open_annotation:
                    self._open_annotation_at(event.position().toPoint())
            event.accept()
            return
        if self._snapshot_start is not None and event.button() == Qt.MouseButton.LeftButton:
            rect = QRect(self._snapshot_start, event.position().toPoint()).normalized()
            self._cancel_pointer_gesture()
            self.copy_snapshot(rect)
            event.accept()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        was_dragging = self._dragging
        self._dragging = False
        if was_dragging and self._pen_mode and self.has_selection():
            self._emit_highlight(self._pen_color)
            self._clear_selection()
            self.selection_changed.emit(False)
        else:
            self.selection_changed.emit(self.has_selection())
        self.viewport().update()

    def has_selection(self) -> bool:
        return (
            self._selection is not None
            and self._selection.isValid()
            and bool(self._selection.text().strip())
        )

    def selected_text(self) -> str:
        return self._selection.text() if self.has_selection() else ""

    def copy_selection(self) -> bool:
        if self.has_selection():
            QApplication.clipboard().setText(self._selection.text())
            return True
        return False

    def _emit_highlight(self, color: str) -> None:
        if not self.has_selection():
            return
        rects = []
        for poly in self._selection.bounds():
            br = poly.boundingRect()
            rects.append((br.x(), br.y(), br.width(), br.height()))
        if not rects:
            return
        self.highlight_requested.emit(
            {
                "page": self._sel_page,
                "rects": rects,
                "text": self._selection.text(),
                "color": color,
            }
        )

    def highlight_selection(self, color: str | None = None) -> bool:
        """Turn the current selection into a highlight request (manual trigger)."""
        if not self.has_selection():
            return False
        color = color or self._pen_color
        self._pen_color = color
        self._emit_highlight(color)
        self._clear_selection()
        self.selection_changed.emit(False)
        self.viewport().update()
        return True

    def highlight_at(self, pos) -> str | None:
        """Return the id of the saved highlight under a viewport position."""
        page, pt = self._pos_to_page(pos)
        if page is None or pt is None:
            return None
        for hl in reversed(self._highlights_by_page.get(page, ())):
            for r in hl.rects:
                if QRectF(r.x, r.y, r.w, r.h).contains(pt):
                    return hl.id
        return None

    def _latest_highlight_id(self) -> str | None:
        if not self._highlights:
            return None
        idx, highlight = max(
            enumerate(self._highlights),
            key=lambda item: (item[1].created or "", item[0]),
        )
        return highlight.id

    def undo_last_highlight(self) -> bool:
        hid = self._latest_highlight_id()
        if not hid:
            return False
        self.highlight_delete_requested.emit(hid)
        return True

    def _clear_selection(self):
        self._selection = None
        self._sel_page = -1
        self._sel_start = None
        self._dragging = False

    def keyPressEvent(self, event):
        if self._handle_reading_key(event):
            return
        if event.key() == Qt.Key.Key_Escape and (
            self._snapshot_mode or self._space_pan
            or self._pan_button != Qt.MouseButton.NoButton
        ):
            self._cancel_pointer_gesture()
            event.accept()
            return
        if (
            event.key() == Qt.Key.Key_Space
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
            and self._page_sizes
        ):
            if not event.isAutoRepeat():
                self._space_pan = True
                self._dragging = False
                self._sel_start = None
                self._update_pointer_cursor()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self._annotation_card.isVisible():
            self.close_annotation_card()
            event.accept()
            return
        if event.matches(QKeySequence.StandardKey.Copy) and self.copy_selection():
            event.accept()
            return
        if (
            self._pen_mode
            and event.matches(QKeySequence.StandardKey.Undo)
            and self.undo_last_highlight()
        ):
            event.accept()
            return
        if (
            event.key() == Qt.Key.Key_H
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
            and self.highlight_selection()
        ):
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self._space_pan = False
                if self._pan_button == Qt.MouseButton.LeftButton and not self._hand_mode:
                    self._pan_button = Qt.MouseButton.NoButton
                self._update_pointer_cursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def start_snapshot(self) -> None:
        if not self._page_sizes:
            return
        self._cancel_pointer_gesture()
        self._clear_selection()
        self.selection_changed.emit(False)
        self._snapshot_mode = True
        self._update_pointer_cursor()
        self.setFocus()
        self.viewport().update()
        self.status_message.emit("快照：拖曳框選可見區域，放開後複製圖片；Esc 取消")

    def copy_snapshot(self, rect: QRect) -> bool:
        # TODO(docs/upgrades/2026-09-21-remaining-work.md): Offer full-page export separately.
        rect = rect.intersected(self.viewport().rect())
        if not self._page_sizes or rect.width() < 3 or rect.height() < 3:
            return False
        pixmap = self.viewport().grab(rect)
        if pixmap.isNull():
            return False
        QApplication.clipboard().setPixmap(pixmap)
        self.status_message.emit("已將可見區域快照複製為圖片，可貼到其他程式")
        return True

    def _menu_zoom(self, factor: float, pos: QPoint) -> None:
        self.set_zoom_factor(
            max(self._WHEEL_MIN_ZOOM, min(self._WHEEL_MAX_ZOOM, factor)), anchor=pos
        )
        self.zoom_changed.emit(self._zoom_factor)

    def document_info(self) -> str:
        if not self._path or not self._page_sizes:
            return "尚未開啟 PDF"
        rows = [f"檔案：{self._path.name}", f"位置：{self._path}", f"頁數：{len(self._page_sizes)}"]
        try:
            rows.append(f"檔案大小：{self._path.stat().st_size:,} 位元組")
        except OSError:
            rows.append("檔案大小：無法取得")
        for field, label in (
            (QPdfDocument.MetaDataField.Title, "標題"),
            (QPdfDocument.MetaDataField.Author, "作者"),
            (QPdfDocument.MetaDataField.Subject, "主旨"),
            (QPdfDocument.MetaDataField.Creator, "建立工具"),
            (QPdfDocument.MetaDataField.Producer, "PDF 產生器"),
        ):
            value = self._doc.metaData(field)
            if value:
                rows.append(f"{label}：{value}")
        return "\n".join(rows)

    def show_document_info(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("PDF 文件資訊")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(self.document_info())
        box.exec()

    def _build_context_menu(self, pos: QPoint) -> QMenu:
        menu = QMenu(self)
        menu.setStyleSheet(menu_stylesheet(self._theme))
        ready = bool(self._page_sizes)
        select = menu.addAction("文字選取工具")
        select.setCheckable(True)
        select.setChecked(not self._hand_mode and not self._pen_mode)
        select.triggered.connect(lambda: self.set_hand_mode(False))
        hand = menu.addAction("手形工具（拖曳移動）")
        hand.setCheckable(True)
        hand.setChecked(self._hand_mode)
        hand.triggered.connect(lambda: self.set_hand_mode(True))
        snapshot = menu.addAction("拍攝快照（框選複製圖片）")
        snapshot.setEnabled(ready)
        snapshot.triggered.connect(self.start_snapshot)
        hint = menu.addAction("按住空白鍵＋左鍵，或中鍵拖曳")
        hint.setEnabled(False)
        menu.addSeparator()
        hit_highlight_id = self.highlight_at(pos)
        if hit_highlight_id:
            delete = menu.addAction("刪除此螢光標記")
            delete.triggered.connect(
                lambda _checked=False, hid=hit_highlight_id: (
                    self.highlight_delete_requested.emit(hid)
                )
            )
            menu.addSeparator()
        if self.has_selection():
            copy = menu.addAction("複製")
            copy.triggered.connect(self.copy_selection)
            translate = menu.addAction("翻譯選取內容")
            translate.triggered.connect(
                lambda _checked=False: self.translate_requested.emit(
                    self.selected_text()
                )
            )
            from .selection_lookup import append_lookup_actions

            append_lookup_actions(menu, self.selected_text())
            sub = menu.addMenu("螢光標記")
            for hex_color, label in PALETTE:
                act = sub.addAction(label)
                act.triggered.connect(
                    lambda _checked=False, c=hex_color: self.highlight_selection(c)
                )
        else:
            copy = menu.addAction("複製選取文字")
            copy.setEnabled(False)
        menu.addSeparator()
        page, _ = self._pos_to_page(pos)
        note_page = page if page is not None else self.current_page()
        note = menu.addAction(f"新增頁面註記（第 {note_page + 1} 頁）")
        note.setEnabled(ready)
        note.triggered.connect(lambda: self.page_note_requested.emit(note_page))
        find = menu.addAction("尋找文字\tCtrl+F")
        find.setEnabled(ready)
        find.triggered.connect(self.find_requested.emit)
        menu.addSeparator()
        for label, factor in (
            ("放大", min(self._WHEEL_MAX_ZOOM, self._zoom_factor * 1.25)),
            ("縮小", max(self._WHEEL_MIN_ZOOM, self._zoom_factor / 1.25)),
            ("符合頁面寬度", 1.0),
        ):
            action = menu.addAction(label)
            action.setEnabled(ready and abs(factor - self._zoom_factor) > 1e-6)
            action.triggered.connect(lambda _checked=False, f=factor: self._menu_zoom(f, pos))
        menu.addSeparator()
        reading = menu.addMenu("閱讀選項")
        self._add_reading_menu(reading, ready)
        info = menu.addAction("文件資訊")
        info.setEnabled(ready)
        info.triggered.connect(self.show_document_info)
        return menu

    def contextMenuEvent(self, event):
        self._cancel_pointer_gesture()
        pos = self.viewport().mapFromGlobal(event.globalPos())
        if event.reason() == event.Reason.Keyboard:
            pos = self.viewport().rect().center()
        menu = self._build_context_menu(pos)
        try:
            menu.exec(self.viewport().mapToGlobal(pos))
        finally:
            menu.deleteLater()
        event.accept()

    # ================= highlighter state =================
    def set_highlights(self, highlights) -> None:
        self._highlights = list(highlights or [])
        by_page: dict[int, list] = {}
        for highlight in self._highlights:
            by_page.setdefault(highlight.page, []).append(highlight)
        self._highlights_by_page = by_page
        self.viewport().update()

    def set_pen_mode(self, on: bool) -> None:
        changed = self._pen_mode != bool(on)
        self._cancel_pointer_gesture()
        self._pen_mode = bool(on)
        if on:
            self._hand_mode = False
        self._update_pointer_cursor()
        if changed:
            self.pen_mode_changed.emit(self._pen_mode)

    def pen_mode(self) -> bool:
        return self._pen_mode

    def set_pen_color(self, color: str) -> None:
        self._pen_color = color or DEFAULT_COLOR

    def pen_color(self) -> str:
        return self._pen_color

    # ================= embedded annotations =================
    def set_embedded_annotations(self, entries) -> None:
        """Adopt the Acrobat-authored annotations to draw over the pages."""
        self._embedded_annotations = list(entries or [])
        self._embedded_replies = {
            parent.xref: replies
            for parent, replies in build_annotation_threads(self._embedded_annotations)
        }
        self._clear_annotation_flash()
        self.close_annotation_card()
        self._sync_auto_cards()
        self.viewport().update()

    def embedded_annotations(self) -> list:
        return list(self._embedded_annotations)

    def flash_embedded_annotation(self, xref: int | None) -> None:
        """Briefly ring one annotation, e.g. after a click in the sidebar."""
        self._flash_annotation_xref = int(xref) if xref else None
        if self._flash_annotation_xref is None:
            self._flash_timer.stop()
        else:
            self._flash_timer.start()
        self.viewport().update()

    def show_annotation_card(self, entry) -> bool:
        """Open the non-modal card for *entry* beside its mark on the page."""
        if entry is None or not self._page_tops:
            return False
        if not (0 <= entry.page < len(self._page_tops)):
            return False
        ox = self.horizontalScrollBar().value()
        oy = self.verticalScrollBar().value()
        replies = self._embedded_replies.get(entry.xref, ())
        anchor = pdf_annotation_overlay.card_anchor(
            entry, self._screen_mapper(entry.page, ox, oy), replies
        )
        dragged = self._dragged_position(entry, ox, oy)
        if dragged is not None:
            self._annotation_card.show_pinned(
                entry, replies, QRect(dragged, QSize(1, 1)), self.viewport().rect()
            )
        else:
            self._annotation_card.show_for(
                entry, replies, anchor.toRect(), self.viewport().rect()
            )
        return True

    def _reposition_annotation_card(self) -> None:
        """Keep the click-opened card attached to its mark after a zoom.

        Scrolling dismisses the card, but a zoom or a window resize re-lays the
        page underneath it; without this the card would sit at a stale spot
        pointing at nothing.
        """
        card = getattr(self, "_annotation_card", None)
        if card is None or not card.isVisible():
            return
        entry = card.entry()
        if entry is None or not self._page_tops:
            return
        if not (0 <= entry.page < len(self._page_tops)):
            card.dismiss()
            return
        ox = self.horizontalScrollBar().value()
        oy = self.verticalScrollBar().value()
        replies = self._embedded_replies.get(entry.xref, ())
        dragged = self._dragged_position(entry, ox, oy)
        if dragged is not None:
            card.show_pinned(
                entry, replies, QRect(dragged, QSize(1, 1)), self.viewport().rect()
            )
            return
        anchor = pdf_annotation_overlay.card_anchor(
            entry, self._screen_mapper(entry.page, ox, oy), replies
        )
        card.show_for(entry, replies, anchor.toRect(), self.viewport().rect())

    def leader_dirty_rect(self) -> QRect:
        """The viewport region the leader lines occupied when last painted."""
        return QRect(self._leader_dirty_rect)

    def _leader_endpoints(self):
        """(start, end) viewport points for every visible popup leader line."""
        pairs = []
        cards = getattr(self, "_auto_cards", None)
        if not cards or not self._page_tops:
            return pairs
        ox = self.horizontalScrollBar().value()
        oy = self.verticalScrollBar().value()
        by_xref = {e.xref: e for e in self._embedded_annotations if e.xref}
        for xref, card in cards.items():
            entry = by_xref.get(xref)
            if entry is None or not card.isVisible():
                continue
            if not (0 <= entry.page < len(self._page_tops)):
                continue
            x, y, w, h = entry.rect
            box = self._screen_mapper(entry.page, ox, oy)(x, y, w, h)
            geometry = card.geometry()
            pairs.append(
                (
                    QPointF(box.right(), box.top()),
                    QPointF(geometry.left(), geometry.center().y()),
                    entry.color or "#ffb300",
                )
            )
        return pairs

    def _leader_bounds(self) -> QRect:
        bounds = QRect()
        for start, end, _color in self._leader_endpoints():
            segment = QRectF(start, end).normalized().toRect()
            bounds = segment if bounds.isNull() else bounds.united(segment)
        return bounds

    def _sync_leader_region(self) -> None:
        """Repaint wherever a leader line was, and wherever it now is.

        Without the union of the two, dragging a card smears its old line
        across the page in disconnected fragments: only the card's own
        rectangle gets repainted as it moves.
        """
        previous = self._leader_dirty_rect
        current = self._leader_bounds()
        self._leader_dirty_rect = current
        region = current
        if not previous.isNull():
            region = previous if region.isNull() else region.united(previous)
        if region.isNull():
            return
        self.viewport().update(region.adjusted(-3, -3, 3, 3))

    def _new_card(self) -> PdfAnnotationCard:
        """Build a card wired to this view's write-request signals."""
        card = PdfAnnotationCard(self.viewport())
        card.apply_theme(self._theme)
        card.set_author(self._annotation_author)
        card.set_write_blocked(self._annotation_write_blocked)
        card.reply_submitted.connect(self.annotation_reply_requested.emit)
        card.edit_submitted.connect(self.annotation_edit_requested.emit)
        card.delete_requested.connect(self.annotation_delete_requested.emit)
        card.moved.connect(lambda c=card: self._remember_card_offset(c))
        card.dragging.connect(self._sync_leader_region)
        card.closed.connect(self._sync_leader_region)
        return card

    def set_annotation_author(self, author: str) -> None:
        """Whose annotations may be edited or deleted from a card."""
        self._annotation_author = str(author or "").strip()
        for card in self._all_cards():
            card.set_author(self._annotation_author)

    def set_annotation_write_blocked(self, reason: str) -> None:
        """Disable the reply boxes, showing *reason* (empty re-enables them)."""
        self._annotation_write_blocked = str(reason or "")
        for card in self._all_cards():
            card.set_write_blocked(self._annotation_write_blocked)

    def annotation_author(self) -> str:
        return self._annotation_author

    def _all_cards(self):
        cards = [getattr(self, "_annotation_card", None)]
        cards.extend(getattr(self, "_auto_cards", {}).values())
        return [c for c in cards if c is not None]

    def _annotation_origin(self, entry, ox: int, oy: int):
        """Top-left of the annotation's own rect, in viewport pixels."""
        box = self._screen_mapper(entry.page, ox, oy)(*entry.rect)
        return box.topLeft()

    def _remember_card_offset(self, card) -> None:
        entry = card.entry()
        if entry is None or not entry.xref or not self._page_tops:
            return
        ox = self.horizontalScrollBar().value()
        oy = self.verticalScrollBar().value()
        origin = self._annotation_origin(entry, ox, oy)
        scale = self._scale or 1.0
        self._card_offsets[entry.xref] = (
            (card.x() - origin.x()) / scale,
            (card.y() - origin.y()) / scale,
        )

    def _dragged_position(self, entry, ox: int, oy: int):
        """Where the reader last dragged this annotation's card, or None."""
        offset = self._card_offsets.get(entry.xref)
        if offset is None:
            return None
        origin = self._annotation_origin(entry, ox, oy)
        scale = self._scale or 1.0
        return QPoint(
            int(origin.x() + offset[0] * scale),
            int(origin.y() + offset[1] * scale),
        )

    def auto_cards(self) -> dict:
        """The self-opening ``/Popup`` cards currently on screen, by xref."""
        return dict(self._auto_cards)

    def _popup_screen_rect(self, entry, ox: int, oy: int):
        rect = entry.popup_rect or entry.rect
        return self._screen_mapper(entry.page, ox, oy)(*rect).toRect()

    def _sync_auto_cards(self) -> None:
        """Create/position/retire the cards for annotations with /Open popups."""
        cards = getattr(self, "_auto_cards", None)
        if cards is None:
            return
        wanted = {}
        if self._page_tops:
            for entry in self._embedded_annotations:
                if (
                    entry.popup_open
                    and entry.xref
                    and entry.in_reply_to is None
                    and entry.xref not in self._popup_dismissed
                    and 0 <= entry.page < len(self._page_tops)
                ):
                    wanted[entry.xref] = entry
        for xref in list(cards):
            if xref not in wanted:
                cards.pop(xref).deleteLater()
        ox = self.horizontalScrollBar().value()
        oy = self.verticalScrollBar().value()
        for xref, entry in wanted.items():
            card = cards.get(xref)
            if card is None:
                card = self._new_card()
                card.closed.connect(
                    lambda x=xref: self._on_auto_card_dismissed(x)
                )
                cards[xref] = card
            dragged = self._dragged_position(entry, ox, oy)
            where = (
                QRect(dragged, QSize(1, 1))
                if dragged is not None
                else self._popup_screen_rect(entry, ox, oy)
            )
            card.show_pinned(
                entry,
                self._embedded_replies.get(xref, ()),
                where,
                self.viewport().rect(),
            )
        self._sync_leader_region()

    def _on_auto_card_dismissed(self, xref: int) -> None:
        self._popup_dismissed.add(int(xref))
        card = self._auto_cards.pop(int(xref), None)
        if card is not None:
            card.deleteLater()
        self._sync_leader_region()
        self.viewport().update()

    def _paint_popup_leaders(self, painter) -> None:
        """Thin connectors from annotations to their self-opened popup cards.

        Without them a card parked off the page margin (where Acrobat puts
        them) reads as unrelated to the passage it belongs to. Drawn once for
        the whole viewport, from the same geometry the dirty-region tracking
        uses, so the two can never disagree about where the line is.
        """
        segments = self._leader_endpoints()
        if not segments:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for start, end, color in segments:
            pen_color = QColor(color)
            pen_color.setAlpha(190)
            pen = QPen(pen_color)
            pen.setWidthF(1.0)
            painter.setPen(pen)
            painter.drawLine(start, end)
        painter.restore()
        self._leader_dirty_rect = self._leader_bounds()

    def _parent_annotation(self, entry):
        """The annotation *entry* replies to, or *entry* itself."""
        if entry.in_reply_to is None:
            return entry
        for candidate in self._embedded_annotations:
            if candidate.xref == entry.in_reply_to:
                return candidate
        return entry

    def close_annotation_card(self) -> None:
        card = getattr(self, "_annotation_card", None)
        if card is not None and card.isVisible():
            card.dismiss()

    def annotation_card(self):
        return self._annotation_card

    def _clear_annotation_flash(self) -> None:
        if self._flash_annotation_xref is None:
            return
        self._flash_annotation_xref = None
        self.viewport().update()

    def embedded_annotation_at(self, pos):
        """The embedded annotation under a viewport position, or None."""
        if not self._embedded_annotations or not self._page_tops:
            return None
        ox = self.horizontalScrollBar().value()
        oy = self.verticalScrollBar().value()
        for page in self._visible_pages():
            hit = pdf_annotation_overlay.annotation_at(
                self._embedded_annotations, page, pos, self._screen_mapper(page, ox, oy)
            )
            if hit is not None:
                return hit
        return None

    def embedded_annotation_tooltip_at(self, pos) -> str:
        """Hover text (author/time/marked text/note/replies) for *pos*."""
        entry = self.embedded_annotation_at(pos)
        if entry is None:
            return ""
        return embedded_annotation_tooltip(
            entry, self._embedded_replies.get(entry.xref, ())
        )

    def viewportEvent(self, event):
        # Tooltips are resolved here rather than via setToolTip() so the text
        # tracks the cursor across several annotations on one page. The hook is
        # viewportEvent because help events are delivered to the viewport.
        if event.type() == QEvent.Type.ToolTip:
            text = self.embedded_annotation_tooltip_at(event.pos())
            if text:
                QToolTip.showText(event.globalPos(), text, self)
            else:
                QToolTip.hideText()
            event.accept()
            return True
        return super().viewportEvent(event)

    # ================= navigation =================
    def jump_to_page(self, page0: int) -> None:
        self._finish_resize_layout()
        if not self._page_tops:
            return
        page0 = max(0, min(int(page0), len(self._page_tops) - 1))
        if self._ensure_page_geometry(page0):
            self._apply_geometry_updates()
        self._restore_document_previews(page0)
        self.verticalScrollBar().setValue(
            max(0, int(self._page_tops[page0]) - self.PAGE_MARGIN)
        )

    def reveal(self, page: int, x: float, y: float, w: float, h: float) -> None:
        """Scroll so the page-point rect (x,y,w,h) is centered in the viewport."""
        self._finish_resize_layout()
        if not self._page_tops or not (0 <= page < len(self._page_tops)):
            return
        s = self._scale
        dx, dy, dw, dh = page_rect_to_display(self._frame(page), x, y, w, h)
        cy = self._page_tops[page] + (dy + dh / 2) * s
        cx = self._page_lefts[page] + (dx + dw / 2) * s
        self.verticalScrollBar().setValue(int(cy - self.viewport().height() / 2))
        self.horizontalScrollBar().setValue(int(cx - self.viewport().width() / 2))

    def current_page(self) -> int:
        if not self._page_tops:
            return 0
        center = self.verticalScrollBar().value() + self.viewport().height() // 2
        p = bisect_right(self._page_tops, center) - 1
        if p >= 0:
            top = self._page_tops[p]
            h = self._page_pix[p][1]
            if top <= center < top + h + self.PAGE_SPACING:
                return self._page_for_horizontal_center(p)
        insertion = bisect_left(self._page_tops, self.verticalScrollBar().value())
        candidates = {max(0, insertion - 1), min(len(self._page_tops) - 1, insertion)}
        chosen = min(
            sorted(candidates),
            key=lambda p: abs(self._page_tops[p] - self.verticalScrollBar().value()),
        )
        return self._page_for_horizontal_center(chosen)

    def page_count(self) -> int:
        return self._doc.pageCount()

    def outline(self) -> list[tuple[int, str, int]]:
        return extract_outline(self._path, self._password)

    def load_generation(self) -> int:
        """Generation token for the current load, used to reject stale UI work."""
        return self._load_generation

    def request_outline(self) -> bool:
        """Start one background outline request for the current loaded file."""
        generation = self._load_generation
        if (
            not self._path
            or self._doc.status() != QPdfDocument.Status.Ready
            or self._outline_requested_generation == generation
        ):
            return False
        self._outline_requested_generation = generation
        task = _PdfOutlineTask(generation, self._path, self._password,
                               self._outline_relay.emit)
        self._outline_tasks[generation] = task
        self._outline_pool.start(task, -1)
        return True

    def _submit_painted_outline(self) -> None:
        if self._outline_submit_generation != self._load_generation:
            return
        self.request_outline()
        self._embedded_annotations_submit_timer.start(0)

    def _on_outline_finished(self, generation: int, path, entries) -> None:
        self._outline_tasks.pop(generation, None)
        if generation != self._load_generation or Path(path) != self._path:
            return
        self.outline_ready.emit(generation, path, entries)

    def request_embedded_annotations(self) -> bool:
        """Start one background read of Adobe-style embedded PDF annotations.

        Mirrors ``request_outline``'s generation guard: at most one in-flight
        request per loaded generation, and a stale result (from a document the
        user has since navigated away from) is discarded on arrival.
        """
        generation = self._load_generation
        if (
            not self._path
            or self._doc.status() != QPdfDocument.Status.Ready
            or self._embedded_annotations_requested_generation == generation
        ):
            return False
        self._embedded_annotations_requested_generation = generation
        task = _PdfEmbeddedAnnotationsTask(generation, self._path, self._password,
                                           self._embedded_annotations_relay.emit)
        self._embedded_annotations_tasks[generation] = task
        self._embedded_annotations_pool.start(task, -1)
        return True

    def _on_embedded_annotations_finished(self, generation: int, path, entries) -> None:
        self._embedded_annotations_tasks.pop(generation, None)
        if generation != self._load_generation or Path(path) != self._path:
            return
        self.embedded_annotations_ready.emit(generation, path, entries)

    # ================= search =================
    def search(self, text: str) -> None:
        self._search_index = -1
        self._search_results = []
        self._search_hits_by_page = {}
        self._search.setSearchString(text or "")
        if not text:
            self.search_count_changed.emit(0)
            self.viewport().update()

    def _on_search_count(self):
        count = self._search.count()
        self._rebuild_search_results(count)
        self.search_count_changed.emit(count)
        if count > 0 and self._search_index < 0:
            self._search_index = 0
            self._scroll_to_search(0)
        self.viewport().update()

    def _rebuild_search_results(self, count: int) -> None:
        results = []
        for i in range(count):
            link = self._search.resultAtIndex(i)
            rects = list(link.rectangles())
            results.append((link.page(), rects))
        self._search_results = results
        by_page: dict[int, list] = {}
        for index, (page, rects) in enumerate(results):
            by_page.setdefault(page, []).append((index, rects))
        self._search_hits_by_page = by_page

    def search_next(self) -> None:
        n = len(self._search_results)
        if n <= 0:
            return
        self._search_index = (self._search_index + 1) % n
        self._scroll_to_search(self._search_index)
        self.viewport().update()

    def search_prev(self) -> None:
        n = len(self._search_results)
        if n <= 0:
            return
        self._search_index = (self._search_index - 1) % n
        self._scroll_to_search(self._search_index)
        self.viewport().update()

    def clear_search(self) -> None:
        self._search_index = -1
        self._search_results = []
        self._search_hits_by_page = {}
        self._search.setSearchString("")
        self.viewport().update()

    def _scroll_to_search(self, idx: int) -> None:
        if not (0 <= idx < len(self._search_results)) or not self._page_tops:
            return
        page, rects = self._search_results[idx]
        if not rects:
            self.jump_to_page(page)
            return
        r = rects[0]
        s = self._scale
        dx, dy, dw, dh = page_rect_to_display(
            self._frame(page), r.x(), r.y(), r.width(), r.height()
        )
        cy = self._page_tops[page] + (dy + dh / 2) * s
        cx = self._page_lefts[page] + (dx + dw / 2) * s
        self.verticalScrollBar().setValue(int(cy - self.viewport().height() / 2))
        self.horizontalScrollBar().setValue(int(cx - self.viewport().width() / 2))

    # ================= zoom / theme =================
    def zoom_factor(self) -> float:
        return self._zoom_factor

    def set_zoom_factor(self, factor: float, anchor=None) -> None:
        self._finish_resize_layout()
        self._cancel_pending_wheel_zoom()
        factor = max(0.25, min(5.0, factor))
        if abs(factor - self._zoom_factor) < 1e-6:
            return
        cur = self.current_page()
        anchor_pos = None
        anchor_page = None
        anchor_point = None
        if anchor is not None and self._page_tops:
            anchor_pos = anchor.toPoint() if hasattr(anchor, "toPoint") else anchor
            anchor_page, anchor_point = self._pos_to_page(anchor_pos)
        self._zoom_factor = factor
        self._relayout()
        if (
            anchor_pos is not None
            and anchor_page is not None
            and anchor_point is not None
            and 0 <= anchor_page < len(self._page_tops)
        ):
            display_x, display_y = page_point_to_display(
                self._frame(anchor_page), anchor_point.x(), anchor_point.y()
            )
            content_x = self._page_lefts[anchor_page] + display_x * self._scale
            content_y = self._page_tops[anchor_page] + display_y * self._scale
            self.horizontalScrollBar().setValue(
                round(content_x - anchor_pos.x())
            )
            self.verticalScrollBar().setValue(
                round(content_y - anchor_pos.y())
            )
        else:
            self.jump_to_page(cur)
        self._defer_exact_render()
        self.viewport().update()

    # ================= reading upgrades =================
    def _install_reading_chrome(self) -> None:
        prefs = load_pdf_reading_prefs()
        self._night_mode = prefs.night_mode
        self._ruler_enabled = prefs.ruler
        self._thumbs_visible = prefs.thumbnails
        self._dual_page = prefs.dual_page
        self._cover_alone = prefs.cover_alone
        self._rotation = prefs.rotation
        self._crop_margins = prefs.crop_margins
        self._smart_jump = prefs.smart_jump
        self._crops: dict[int, tuple[float, float, float, float] | None] = {}
        self._ruler_top = 0.0
        self._ruler_height = 28.0
        self._night_cache: dict[tuple, QPixmap] = {}
        self._night_pending: set[tuple] = set()
        self._jump_targets: dict[tuple[str, str], JumpTarget] = {}
        self._jump_words: dict[int, list] = {}
        self._jump_hits: dict[int, list] = {}
        self._jump_generation = -1
        self._jump_anchor = QPoint()
        self._jump_target: JumpTarget | None = None
        self._hover_hit = None
        self._jump_cancel = Event()
        self._jump_tasks: list[QRunnable] = []
        self._jump_hit_pending: set[int] = set()
        self._pending_jump_click: QPoint | None = None
        self._night_tasks: list[QRunnable] = []
        self._jump_relay = WorkerRelay(self, self._on_jump_worker)
        self._night_relay = WorkerRelay(self, self._on_night_ready)
        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.setInterval(280)
        self._hover_timer.timeout.connect(self._open_hover_preview)
        # Outline extraction is deferred until after the first paint. Starting a
        # second pool job inside load() has left unrelated QRunnable tasks alive.
        self._jump_scan_timer = QTimer(self)
        self._jump_scan_timer.setSingleShot(True)
        self._jump_scan_timer.timeout.connect(self._submit_jump_scan)
        self._thumbs = PdfThumbnailSidebar(self)
        self._thumbs.page_activated.connect(self.jump_to_page)
        self._thumbs.hide()
        self._jump_preview = PdfJumpPreview(self.viewport())
        self._jump_preview.jump_requested.connect(self._jump_to_preview_target)
        self._jump_preview.dismissed.connect(self.viewport().update)
        self._ruler_button = QToolButton(self.viewport())
        self._ruler_button.setText("閱讀尺")
        self._ruler_button.setCheckable(True)
        self._ruler_button.setChecked(self._ruler_enabled)
        self._ruler_button.setAccessibleName("切換閱讀尺（Alt+R）")
        self._ruler_button.setToolTip("切換閱讀尺（Alt+R）")
        self._ruler_button.clicked.connect(self.toggle_reading_ruler)
        self._tools_button = QToolButton(self.viewport())
        self._tools_button.setText("閱讀")
        self._tools_button.setAccessibleName("PDF 閱讀選項")
        self._tools_button.setToolTip("夜間模式、雙頁、旋轉、裁邊、縮圖與智慧跳轉")
        self._tools_button.clicked.connect(self._show_reading_tools)
        self._apply_thumbnail_margins()
        self._place_reading_controls()

    def reading_prefs(self) -> PdfReadingPrefs:
        return PdfReadingPrefs(
            night_mode=self._night_mode,
            ruler=self._ruler_enabled,
            thumbnails=self._thumbs_visible,
            dual_page=self._dual_page,
            cover_alone=self._cover_alone,
            rotation=self._rotation,
            crop_margins=self._crop_margins,
            smart_jump=self._smart_jump,
        )

    def _persist_reading_prefs(self) -> None:
        save_pdf_reading_prefs(self.reading_prefs())

    def night_mode(self) -> str:
        return self._night_mode

    def set_night_mode(self, mode: str) -> None:
        mode = normalize_night_mode(mode)
        if mode == self._night_mode:
            return
        self._night_mode = mode
        self._night_cache.clear()
        self._night_pending.clear()
        self._persist_reading_prefs()
        self.viewport().update()
        self.status_message.emit(self._night_mode_label())

    def cycle_night_mode(self) -> None:
        self.set_night_mode(next_night_mode(self._night_mode))

    def _night_mode_label(self) -> str:
        return {
            "off": "PDF 夜間模式：關閉",
            "inverted": "PDF 夜間模式：反相深色",
            "warm": "PDF 夜間模式：暖色護眼",
            "inverted_preserve": "PDF 夜間模式：反相並保留圖片色彩",
            "warm_preserve": "PDF 夜間模式：暖色並保留圖片色彩",
        }.get(self._night_mode, "PDF 夜間模式")

    def reading_ruler_enabled(self) -> bool:
        return self._ruler_enabled

    def toggle_reading_ruler(self, enabled: bool | None = None) -> None:
        if enabled is None:
            enabled = not self._ruler_enabled
        self._ruler_enabled = bool(enabled)
        self._ruler_button.setChecked(self._ruler_enabled)
        if self._ruler_enabled:
            top, height = ruler_geometry(
                self.viewport().height() / 2, self._ruler_height, self.viewport().height()
            )
            self._ruler_top = top
            self._ruler_height = height
        self._persist_reading_prefs()
        self.viewport().update()

    def ruler_band(self) -> tuple[float, float]:
        return (self._ruler_top, self._ruler_height)

    def set_dual_page(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._dual_page:
            return
        self._dual_page = enabled
        self._persist_reading_prefs()
        self._relayout_for_reading_mode()

    def dual_page(self) -> bool:
        return self._dual_page

    def set_page_rotation(self, rotation: int) -> None:
        from .pdf_page_transform import normalize_rotation

        rotation = normalize_rotation(rotation)
        if rotation == self._rotation:
            return
        self._rotation = rotation
        self._persist_reading_prefs()
        self._relayout_for_reading_mode()

    def page_rotation(self) -> int:
        return self._rotation

    def rotate_page_clockwise(self) -> None:
        self.set_page_rotation(rotate_clockwise(self._rotation))

    def rotate_page_counterclockwise(self) -> None:
        self.set_page_rotation(rotate_counterclockwise(self._rotation))

    def set_crop_margins(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._crop_margins:
            return
        self._crop_margins = enabled
        if not enabled:
            self._crops.clear()
        self._persist_reading_prefs()
        self._relayout_for_reading_mode()

    def crop_margins(self) -> bool:
        return self._crop_margins

    def set_page_crop(self, page: int, crop: tuple[float, float, float, float] | None) -> None:
        """Record a crop for *page*. Used by tests and by margin detection."""
        self._crops[int(page)] = crop
        if 0 <= page < len(self._page_sizes):
            self._geometry_dirty.add(page)
            self._apply_geometry_updates()
            self.viewport().update()

    def set_thumbnails_visible(self, visible: bool) -> None:
        visible = bool(visible)
        if visible == self._thumbs_visible:
            self._apply_thumbnail_margins()
            return
        self._thumbs_visible = visible
        self._persist_reading_prefs()
        self._apply_thumbnail_margins()
        self._on_document_reading_ready()
        self._schedule_render_dispatch()
        if self._page_tops:
            self._relayout()
        self.viewport().update()

    def thumbnails_visible(self) -> bool:
        return self._thumbs_visible

    def set_smart_jump(self, enabled: bool) -> None:
        self._smart_jump = bool(enabled)
        self._persist_reading_prefs()
        self.status_message.emit(
            "智慧跳轉：懸停即可預覽" if self._smart_jump else "智慧跳轉：按住 Alt 懸停或點擊"
        )

    def smart_jump_enabled(self) -> bool:
        return self._smart_jump

    def jump_targets(self) -> dict:
        return dict(self._jump_targets)

    def set_jump_index(self, targets: dict, words_by_page: dict | None = None) -> None:
        """Install a reference index. Tests use this without scanning a file."""
        self._jump_targets = dict(targets)
        self._jump_words = dict(words_by_page or {})
        self._jump_hits = {
            page: parse_reference_words(words, page)
            for page, words in self._jump_words.items()
        }

    def _relayout_for_reading_mode(self) -> None:
        page = self.current_page() if self._page_tops else 0
        self._relayout()
        if self._page_tops:
            self.jump_to_page(page)
        self._defer_exact_render()
        self.viewport().update()

    def _display_point_size(self, page: int) -> tuple[float, float]:
        size = self._page_sizes[page]
        crop = self._crops.get(page) if self._crop_margins else None
        return display_point_size(size.width(), size.height(), self._rotation, crop)

    def _frame(self, page: int) -> PageFrame:
        if not (0 <= page < len(self._page_sizes)):
            return PageFrame(1.0, 1.0)
        size = self._page_sizes[page]
        crop = self._crops.get(page) if self._crop_margins else None
        return PageFrame(size.width(), size.height(), self._rotation, crop)

    def _uses_display_transform(self, page: int) -> bool:
        if not (0 <= page < len(self._page_sizes)):
            return False
        return not self._frame(page).identity

    def _source_logical_size(self, page: int) -> tuple[int, int]:
        size = self._page_sizes[page]
        return (
            max(1, round(size.width() * self._scale)),
            max(1, round(size.height() * self._scale)),
        )

    def _row_start(self, page: int) -> int:
        if page <= 0 or not self._page_tops:
            return max(0, page)
        top = self._page_tops[page]
        while page > 0 and self._page_tops[page - 1] == top:
            page -= 1
        return page

    def _page_for_horizontal_center(self, page: int) -> int:
        if not self._page_tops or not (0 <= page < len(self._page_tops)):
            return page
        start = self._row_start(page)
        end = start
        while end + 1 < len(self._page_tops) and self._page_tops[end + 1] == self._page_tops[start]:
            end += 1
        if start == end:
            return page
        center_x = self.horizontalScrollBar().value() + self.viewport().width() // 2
        for candidate in range(start, end + 1):
            left = self._page_lefts[candidate]
            if left <= center_x <= left + self._page_pix[candidate][0]:
                return candidate
        return page

    def _relayout_dual(self, viewport_width: int) -> None:
        sizes = [self._display_point_size(index) for index in range(len(self._page_sizes))]
        rows_width = []
        from .pdf_page_transform import spread_rows

        for row in spread_rows(len(sizes), True, self._cover_alone):
            rows_width.append(sum(sizes[page][0] for page in row))
        max_w = max(rows_width, default=1.0) or 1.0
        gap = self.PAGE_SPACING
        fit = max(1.0, viewport_width - 2 * self.PAGE_MARGIN - gap)
        self._scale = max(0.05, fit / max_w) * self._zoom_factor
        layout = layout_document(
            [(size.width(), size.height()) for size in self._page_sizes],
            scale=self._scale,
            viewport_width=viewport_width,
            margin=self.PAGE_MARGIN,
            spacing=self.PAGE_SPACING,
            dual=True,
            cover_alone=self._cover_alone,
            rotation=self._rotation,
            crops=self._crops if self._crop_margins else {},
            column_gap=gap,
        )
        self._page_tops = layout.tops
        self._page_lefts = layout.lefts
        self._page_pix = layout.pixels
        self._content_w = layout.content_width
        self._content_h = layout.content_height
        self._update_scrollbars()
        self._sync_auto_cards()
        self._reposition_annotation_card()

    def _place_reading_controls(self) -> None:
        if not hasattr(self, "_ruler_button"):
            return
        margin = 8
        tools = self._tools_button.sizeHint()
        ruler = self._ruler_button.sizeHint()
        right = self.viewport().width() - margin
        self._tools_button.resize(tools)
        self._ruler_button.resize(ruler)
        self._tools_button.move(max(margin, right - tools.width()), margin)
        self._ruler_button.move(
            max(margin, right - tools.width() - ruler.width() - 6), margin
        )
        self._tools_button.raise_()
        self._ruler_button.raise_()
        if self._jump_preview.isVisible():
            self._jump_preview.raise_()

    def _place_thumbnail_sidebar(self) -> None:
        if not hasattr(self, "_thumbs"):
            return
        width = self._thumbs.preferred_width() if self._thumbs_visible else 0
        self._thumbs.setGeometry(0, 0, width, self.height())

    def _apply_thumbnail_margins(self) -> None:
        width = self._thumbs.preferred_width() if self._thumbs_visible else 0
        self.setViewportMargins(width, 0, 0, 0)
        self._thumbs.setVisible(self._thumbs_visible)
        self._place_thumbnail_sidebar()

    def _sync_thumbnail_page(self) -> None:
        if self._thumbs_visible and self._page_sizes:
            self._thumbs.set_current_page(self.current_page())

    def _on_document_reading_ready(self) -> None:
        self._crops.clear()
        self._jump_words.clear()
        self._jump_hits.clear()
        self._jump_targets.clear()
        self._jump_preview.dismiss()
        count = len(self._page_sizes)
        self._thumbs.set_page_count(count)
        self._sync_thumbnail_page()
        if self._path and count and self._doc.status() == QPdfDocument.Status.Ready:
            self._start_jump_scan()

    def _thumbnail_render_specs(self, dpr100: int) -> list[PdfRenderSpec]:
        if not self._thumbs_visible or not self._page_sizes:
            return []
        specs: list[PdfRenderSpec] = []
        for page in self._thumbs.visible_pages():
            if page >= len(self._page_sizes) or self._thumbs.pixmap_for(page) is not None:
                continue
            size = self._page_sizes[page]
            width = THUMB_WIDTH
            height = max(1, round(width * size.height() / max(1.0, size.width())))
            key = ("thumb", self._load_generation, page, width, height)
            specs.append(
                PdfRenderSpec(
                    key,
                    self._load_generation,
                    self._layout_epoch,
                    page,
                    "thumb",
                    dpr100,
                    (width, height),
                )
            )
        return specs

    def _accept_thumbnail(self, spec: PdfRenderSpec, image: QImage) -> None:
        if image.isNull() or not self._thumbs_visible:
            self._pump_render_queue()
            return
        pixmap = QPixmap.fromImage(image)
        if self._night_mode != "off":
            pixmap = QPixmap.fromImage(recolor_image(image, self._night_mode))
        self._thumbs.store_pixmap(spec.page, pixmap)
        self._pump_render_queue()

    def _draw_night_pixmap(self, painter, target, pixmap, key, *, smooth: bool) -> None:
        cached = self._night_cache.get((key, self._night_mode))
        if cached is not None:
            pixmap = cached
        self._draw_cached_pixmap(painter, target, pixmap, smooth=smooth)

    def _compose_night_if_needed(self, painter, key, target) -> None:
        if self._night_mode == "off":
            return
        if key is not None and (key, self._night_mode) in self._night_cache:
            return
        painter.save()
        painter.setClipRect(target)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Difference)
        painter.fillRect(target, QColor(255, 255, 255))
        if self._night_mode.startswith("warm"):
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
            painter.fillRect(target, QColor(255, 240, 199))
        painter.restore()

    def _paint_transformed_raster(
        self, painter, page, sx, sy, logical_w, logical_h
    ) -> bool:
        target = QRectF(sx, sy, logical_w, logical_h)
        painter.fillRect(target, QColor("#ffffff"))
        pixmap = self._pixmap_for_source(page)
        if pixmap is None:
            return False
        frame = self._frame(page)
        left, top, right, bottom = frame.visible_box()
        source = QRectF(
            left / frame.page_width * pixmap.width(),
            top / frame.page_height * pixmap.height(),
            (right - left) / frame.page_width * pixmap.width(),
            (bottom - top) / frame.page_height * pixmap.height(),
        )
        painter.save()
        painter.setClipRect(target)
        if frame.rotation == 0:
            painter.drawPixmap(target, pixmap, source)
        else:
            painter.translate(target.center())
            painter.rotate(frame.rotation)
            if frame.rotation in (90, 270):
                drawn = QRectF(-target.height() / 2, -target.width() / 2, target.height(), target.width())
            else:
                drawn = QRectF(-target.width() / 2, -target.height() / 2, target.width(), target.height())
            painter.drawPixmap(drawn, pixmap, source)
        painter.restore()
        key = self._source_cache_key(page)
        self._compose_night_if_needed(painter, key, target)
        return True

    def _source_cache_key(self, page: int):
        dpr100 = self._dpr100()
        page_px = self._page_physical_size(page, dpr100)
        return self._page_render_key(page, page_px, dpr100)

    def _pixmap_for_source(self, page: int) -> QPixmap | None:
        dpr100 = self._dpr100()
        page_px = self._page_physical_size(page, dpr100)
        key = self._page_render_key(page, page_px, dpr100)
        cached = self._cache.get(key)
        if cached is not None:
            night = self._night_cache.get((key, self._night_mode))
            return night if night is not None else cached
        preview = self._cache.best_page_preview(
            self._load_generation, page, dpr100, page_px
        )
        if preview is None:
            return None
        night = self._night_cache.get((preview[0], self._night_mode))
        return night if night is not None else preview[1]

    def _note_rendered_for_reading(self, spec: PdfRenderSpec, image: QImage) -> None:
        if self._crop_margins and spec.kind in {"page", "preview"}:
            self._remember_crop_from_image(spec.page, image)
        if self._night_mode.endswith("_preserve") and spec.kind in {"page", "preview", "tile"}:
            self._schedule_night_recolor(spec.key, image)

    def _schedule_night_recolor(self, key, image: QImage) -> None:
        token = (key, self._night_mode, self._load_generation)
        if token in self._night_pending or (key, self._night_mode) in self._night_cache:
            return
        self._night_pending.add(token)
        copied = image.copy()
        task = _PdfNightRecolorTask(token, copied, self._night_mode, self._night_relay.emit)
        self._night_tasks.append(task)

        from . import background_jobs

        background_jobs.pool().start(task, -1)

    def _on_night_ready(self, token, image) -> None:
        self._night_tasks = [
            task for task in self._night_tasks if getattr(task, "token", None) != token
        ]
        self._night_pending.discard(token)
        key, mode, generation = token
        if generation != self._load_generation or mode != self._night_mode:
            return
        if image is None or image.isNull():
            return
        pixmap = QPixmap.fromImage(image)
        self._night_cache[(key, mode)] = pixmap
        self.viewport().update()

    def _remember_crop_from_image(self, page: int, image: QImage) -> None:
        if page in self._crops or image.isNull():
            return
        grid = _brightness_grid(image)
        box = detect_margin_crop(grid)
        if box is None:
            self._crops[page] = None
            return
        size = self._page_sizes[page]
        crop = grid_crop_to_points(
            box, len(grid[0]), len(grid), size.width(), size.height()
        )
        self._crops[page] = crop
        self._geometry_dirty.add(page)
        self._apply_geometry_updates()

    def _refresh_visible_crops(self) -> None:
        if not self._crop_margins or self._doc.status() != QPdfDocument.Status.Ready:
            return
        changed = False
        for page in self._visible_pages():
            if page in self._crops or page >= len(self._page_sizes):
                continue
            bounds = self._text_bounds_for(page)
            size = self._page_sizes[page]
            rect = None
            if bounds is not None:
                rect = (bounds.x(), bounds.y(), bounds.width(), bounds.height())
            crop = crop_from_content_bounds(size.width(), size.height(), rect)
            self._crops[page] = crop
            if crop is not None:
                self._geometry_dirty.add(page)
                changed = True
        if changed:
            self._apply_geometry_updates()

    def _paint_reading_ruler(self, painter) -> None:
        if not self._ruler_enabled:
            return
        dark = self._theme.name == "dark" or self._night_mode != "off"
        color = QColor(255, 196, 72, 70) if dark else QColor(53, 115, 230, 55)
        edge = QColor(255, 214, 120, 160) if dark else QColor(36, 79, 159, 140)
        band = QRectF(0, self._ruler_top, self.viewport().width(), self._ruler_height)
        painter.fillRect(band, color)
        painter.setPen(QPen(edge, 1))
        painter.drawLine(0, int(self._ruler_top), self.viewport().width(), int(self._ruler_top))
        bottom = int(self._ruler_top + self._ruler_height)
        painter.drawLine(0, bottom, self.viewport().width(), bottom)

    def _track_reading_pointer(self, event) -> None:
        if self._ruler_enabled and not self._dragging:
            top, height = ruler_geometry(
                event.position().y(), self._ruler_height, self.viewport().height()
            )
            if top != self._ruler_top:
                self._ruler_top = top
                self._ruler_height = height
                self.viewport().update()
        self._track_smart_jump(event)

    def _handle_reading_key(self, event) -> bool:
        if event.key() == Qt.Key.Key_Escape and self._jump_preview.isVisible():
            self._jump_preview.dismiss()
            event.accept()
            return True
        mods = event.modifiers()
        alt_only = mods == Qt.KeyboardModifier.AltModifier
        ctrl_alt = mods == (
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
        )
        if alt_only and not event.isAutoRepeat():
            if event.key() == Qt.Key.Key_R:
                self.toggle_reading_ruler()
                event.accept()
                return True
            if event.key() == Qt.Key.Key_N:
                self.cycle_night_mode()
                event.accept()
                return True
            if event.key() == Qt.Key.Key_D:
                self.set_dual_page(not self._dual_page)
                event.accept()
                return True
            if event.key() == Qt.Key.Key_M:
                self.set_crop_margins(not self._crop_margins)
                event.accept()
                return True
            if event.key() == Qt.Key.Key_B:
                self.set_thumbnails_visible(not self._thumbs_visible)
                event.accept()
                return True
            if event.key() == Qt.Key.Key_J:
                self.set_smart_jump(not self._smart_jump)
                event.accept()
                return True
        if ctrl_alt and event.key() == Qt.Key.Key_Right:
            self.rotate_page_clockwise()
            event.accept()
            return True
        if ctrl_alt and event.key() == Qt.Key.Key_Left:
            self.rotate_page_counterclockwise()
            event.accept()
            return True
        if (
            self._ruler_enabled
            and mods == Qt.KeyboardModifier.NoModifier
            and event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down)
        ):
            direction = 1 if event.key() == Qt.Key.Key_Down else -1
            top, height = step_ruler(
                self._ruler_top,
                direction,
                self._ruler_height,
                self.viewport().height(),
                self._ruler_height,
            )
            self._ruler_top = top
            self._ruler_height = height
            self.viewport().update()
            event.accept()
            return True
        return False

    def _add_reading_menu(self, menu: QMenu, ready: bool) -> None:
        ruler = menu.addAction("閱讀尺\tAlt+R")
        ruler.setCheckable(True)
        ruler.setChecked(self._ruler_enabled)
        ruler.triggered.connect(lambda: self.toggle_reading_ruler())
        night = menu.addMenu("夜間模式")
        for mode, label in (
            ("off", "關閉"),
            ("inverted", "反相深色"),
            ("warm", "暖色護眼"),
            ("inverted_preserve", "反相並保留圖片色彩"),
            ("warm_preserve", "暖色並保留圖片色彩"),
        ):
            action = night.addAction(label)
            action.setCheckable(True)
            action.setChecked(self._night_mode == mode)
            action.triggered.connect(lambda _checked=False, chosen=mode: self.set_night_mode(chosen))
        dual = menu.addAction("雙頁檢視\tAlt+D")
        dual.setCheckable(True)
        dual.setChecked(self._dual_page)
        dual.setEnabled(ready)
        dual.triggered.connect(lambda: self.set_dual_page(not self._dual_page))
        clockwise = menu.addAction("順時針旋轉 90°\tCtrl+Alt+Right")
        clockwise.setEnabled(ready)
        clockwise.triggered.connect(self.rotate_page_clockwise)
        counter = menu.addAction("逆時針旋轉 90°\tCtrl+Alt+Left")
        counter.setEnabled(ready)
        counter.triggered.connect(self.rotate_page_counterclockwise)
        crop = menu.addAction("裁切白邊\tAlt+M")
        crop.setCheckable(True)
        crop.setChecked(self._crop_margins)
        crop.setEnabled(ready)
        crop.triggered.connect(lambda: self.set_crop_margins(not self._crop_margins))
        thumbs = menu.addAction("頁面縮圖\tAlt+B")
        thumbs.setCheckable(True)
        thumbs.setChecked(self._thumbs_visible)
        thumbs.triggered.connect(lambda: self.set_thumbnails_visible(not self._thumbs_visible))
        smart = menu.addAction("智慧跳轉懸停預覽\tAlt+J")
        smart.setCheckable(True)
        smart.setChecked(self._smart_jump)
        smart.triggered.connect(lambda: self.set_smart_jump(not self._smart_jump))

    def _show_reading_tools(self) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(menu_stylesheet(self._theme))
        self._add_reading_menu(menu, bool(self._page_sizes))
        menu.exec(self._tools_button.mapToGlobal(self._tools_button.rect().bottomLeft()))
        menu.deleteLater()

    def _apply_reading_theme(self, theme: Theme) -> None:
        if not hasattr(self, "_thumbs"):
            return
        self._thumbs.apply_theme(theme)
        self._jump_preview.apply_theme(theme)
        self._ruler_button.setChecked(self._ruler_enabled)

    def _cancel_jump_work(self) -> None:
        cancel = getattr(self, "_jump_cancel", None)
        if cancel is not None:
            cancel.set()
        if hasattr(self, "_jump_hit_pending"):
            self._jump_hit_pending.clear()
        if hasattr(self, "_pending_jump_click"):
            self._pending_jump_click = None
        timer = getattr(self, "_jump_scan_timer", None)
        if timer is not None:
            timer.stop()

    def _start_jump_scan(self) -> None:
        if not self._path:
            return
        self._cancel_jump_work()
        self._jump_cancel = Event()
        self._jump_scan_generation = self._load_generation
        self._jump_scan_timer.start(0)

    def _submit_jump_scan(self) -> None:
        if (
            not self._path
            or self._jump_scan_generation != self._load_generation
            or self._jump_cancel.is_set()
        ):
            return
        task = _PdfJumpScanTask(
            self._load_generation,
            self._path,
            self._password,
            self._jump_cancel,
            self._jump_relay.emit,
        )
        self._jump_tasks.append(task)

        from . import background_jobs

        background_jobs.pool().start(task, -1)

    def _on_jump_worker(self, kind, *payload) -> None:
        if kind == "targets":
            generation, path, targets = payload
            self._jump_tasks = [
                task
                for task in self._jump_tasks
                if not (
                    isinstance(task, _PdfJumpScanTask) and task.generation == generation
                )
            ]
            if generation != self._load_generation or path != self._path:
                return
            self._jump_targets = targets
            return
        if kind == "hits":
            generation, page, words = payload
            self._jump_hit_pending.discard(page)
            self._jump_tasks = [
                task
                for task in self._jump_tasks
                if not (isinstance(task, _PdfJumpWordsTask) and task.page == page)
            ]
            if generation != self._load_generation:
                return
            self._jump_words[page] = words
            self._jump_hits[page] = parse_reference_words(words, page)
            if self._hover_hit is None and self._smart_jump:
                cursor = self.viewport().mapFromGlobal(QCursor.pos())
                if self.viewport().rect().contains(cursor):
                    _hit, target = self._reference_under(cursor)
                    if target is not None:
                        self._hover_hit = (target, QPoint(cursor))
                        self._hover_timer.start()
            pending = self._pending_jump_click
            if pending is not None:
                self._pending_jump_click = None
                _hit, target = self._reference_under(pending)
                if target is not None:
                    self._open_jump_preview(target, pending)
            return
        if kind == "preview":
            generation, png, title, anchor = payload
            self._jump_tasks = [
                task
                for task in self._jump_tasks
                if not (
                    isinstance(task, _PdfJumpPreviewTask)
                    and task.generation == generation
                )
            ]
            if generation != self._load_generation or not self._jump_preview:
                return
            pixmap = QPixmap()
            if png:
                pixmap.loadFromData(png, "PNG")
            self._show_jump_preview(title, pixmap, anchor)

    def _ensure_page_hits(self, page: int):
        if page in self._jump_hits:
            return self._jump_hits[page]
        if not self._path or page in self._jump_hit_pending:
            return []
        self._jump_hit_pending.add(page)
        task = _PdfJumpWordsTask(
            self._load_generation,
            self._path,
            self._password,
            page,
            self._jump_cancel,
            self._jump_relay.emit,
        )
        self._jump_tasks.append(task)

        from . import background_jobs

        background_jobs.pool().start(task, -1)
        return []

    def _reference_under(self, pos):
        page, point = self._pos_to_page(pos)
        if page is None or point is None:
            return None, None
        hit = reference_at(self._ensure_page_hits(page), point.x(), point.y())
        if hit is None:
            return None, None
        target = resolve_reference(hit, self._jump_targets)
        if target is None or not should_preview(hit, target):
            return hit, None
        return hit, target

    def _handle_smart_jump_click(self, event, pos) -> bool:
        alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        if not alt and not self._smart_jump:
            return False
        if not alt:
            return False
        page, _point = self._pos_to_page(pos)
        if page is not None and page not in self._jump_hits:
            self._pending_jump_click = QPoint(pos)
            self._ensure_page_hits(page)
            return True
        _hit, target = self._reference_under(pos)
        if target is None:
            return False
        self._open_jump_preview(target, pos)
        return True

    def _track_smart_jump(self, event) -> None:
        alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        if self._dragging or not (alt or self._smart_jump):
            self._hover_timer.stop()
            return
        pos = event.position().toPoint()
        _hit, target = self._reference_under(pos)
        if target is None:
            self._hover_timer.stop()
            self._hover_hit = None
            return
        self._hover_hit = (target, pos)
        self._hover_timer.start()

    def _open_hover_preview(self) -> None:
        if not self._hover_hit:
            return
        target, pos = self._hover_hit
        self._open_jump_preview(target, pos)

    def _open_jump_preview(self, target: JumpTarget, pos: QPoint) -> None:
        self._jump_target = target
        self._jump_anchor = QPoint(pos)
        title = f"{_jump_title(target)} · 第 {target.page + 1} 頁"
        if not self._path:
            self._show_jump_preview(title, QPixmap(), pos)
            return
        task = _PdfJumpPreviewTask(
            self._load_generation,
            self._path,
            self._password,
            target.page,
            target.y,
            title,
            pos,
            self._jump_relay.emit,
        )
        self._jump_tasks.append(task)

        from . import background_jobs

        background_jobs.pool().start(task, -1)

    def _show_jump_preview(self, title: str, pixmap: QPixmap, anchor: QPoint) -> None:
        self._jump_preview.show_target(title, pixmap)
        left, top = place_preview(
            anchor.x(),
            anchor.y(),
            self._jump_preview.width(),
            self._jump_preview.height(),
            self.viewport().width(),
            self.viewport().height(),
        )
        self._jump_preview.move(left, top)
        self._jump_preview.raise_()

    def _jump_to_preview_target(self) -> None:
        target = self._jump_target
        self._jump_preview.dismiss()
        if target is None:
            return
        self.reveal(target.page, target.x, target.y, 12.0, max(12.0, target.height))

    def apply_theme(self, theme: Theme) -> None:
        self._theme = theme
        self._bg = QColor(theme.surface_alt)
        self._annotation_card.apply_theme(theme)
        for card in self._auto_cards.values():
            card.apply_theme(theme)
        self._apply_reading_theme(theme)
        self.viewport().update()
