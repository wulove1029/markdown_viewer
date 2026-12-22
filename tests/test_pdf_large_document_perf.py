"""Warm-return layout reuse, bounded geometry ticks, and overlay indexes."""

from pathlib import Path

import pytest
from PySide6.QtCore import QRectF, QSizeF
from PySide6.QtPdf import QPdfDocument

from app.pdf_highlights import PdfHighlight, Rect
from app.pdf_render_cache import PdfRenderCache, PdfRenderMeta
from app.pdf_view import PdfView
from tests.pdf_fixtures import write_pdf


def make_pdf(path, pages=3):
    # Mixed page sizes: write the first page, then append the rest.
    from pypdf import PdfReader, PdfWriter
    writer = PdfWriter()
    for index in range(pages):
        tmp = Path(str(path) + f".{index}.pdf")
        write_pdf(
            tmp,
            width=600 if index % 2 else 420,
            height=800 + index % 3 * 40,
            texts=[(0, 40, 60, f"page {index}", 11)],
        )
        writer.append(PdfReader(str(tmp)))
    with open(path, "wb") as handle:
        writer.write(handle)
    return path


@pytest.fixture
def view(qapp):
    widget = PdfView()
    widget.resize(900, 700)
    widget.show()
    qapp.processEvents()
    widget._render_scheduler.begin_document = lambda *_: True
    widget._render_scheduler.request = lambda *_: False
    yield widget
    widget._geometry_timer.stop()
    widget._render_dispatch_timer.stop()
    widget._outline_submit_timer.stop()
    widget._embedded_annotations_submit_timer.stop()
    widget._doc.close()
    widget.close()
    widget.deleteLater()
    qapp.processEvents()


def _layout(view):
    return (
        list(view._page_tops),
        list(view._page_lefts),
        list(view._page_pix),
        view._content_w,
        view._content_h,
        view._scale,
    )


def test_warm_return_reuses_layout_snapshot_without_full_relayout(view, tmp_path, monkeypatch):
    first = make_pdf(tmp_path / "a.pdf", pages=180)
    other = make_pdf(tmp_path / "b.pdf", pages=12)
    assert view.load(first, restore_page=90)
    while view._geometry_pending:
        view._complete_geometry_batch()
    expected = _layout(view)
    expected_page = view.current_page()
    calls = []
    original = view._relayout

    def counted():
        calls.append(True)
        original()

    monkeypatch.setattr(view, "_relayout", counted)
    assert view.load(other)
    calls.clear()
    assert view.load(first, restore_page=90)
    assert calls == []
    assert _layout(view) == expected
    assert view.current_page() == expected_page
    view._relayout()
    assert _layout(view) == expected


def test_snapshot_falls_back_to_relayout_after_viewport_or_zoom_change(view, tmp_path):
    first = make_pdf(tmp_path / "a.pdf", pages=160)
    other = make_pdf(tmp_path / "b.pdf", pages=8)
    assert view.load(first, restore_page=40)
    while view._geometry_pending:
        view._complete_geometry_batch()
    view.load(other)
    view.resize(view.width() + 80, view.height())
    view._finish_resize_layout(force=True)
    assert view.load(first, restore_page=40)
    resized = _layout(view)
    view._relayout()
    assert _layout(view) == resized

    view.load(other)
    view.set_zoom_factor(1.4)
    assert view.load(first, restore_page=40)
    zoomed = _layout(view)
    view._relayout()
    assert _layout(view) == zoomed
    assert view._zoom_factor == pytest.approx(1.4)


def test_reload_drops_stale_layout_snapshot(view, tmp_path):
    path = make_pdf(tmp_path / "a.pdf", pages=40)
    assert view.load(path)
    signature = view._geometry_signature
    view._remember_layout_snapshot()
    assert signature in view._layout_snapshots
    view.invalidate_cached_document(path)
    assert signature not in view._layout_snapshots
    assert view.load(path, force_reload=True)
    assert view.page_count() == 40


def test_geometry_batch_measures_a_bounded_page_count(view, tmp_path, monkeypatch):
    path = make_pdf(tmp_path / "large.pdf", pages=220)
    assert view.load(path, restore_page=10)
    pending_before = len(view._geometry_pending)
    assert pending_before > view._GEOMETRY_BATCH_PAGES
    measured = []
    original = view._doc.pagePointSize

    def counted(index):
        measured.append(index)
        return original(index)

    monkeypatch.setattr(view._doc, "pagePointSize", counted)
    view._complete_geometry_batch()
    # Neighbour discovery plus the capped batch stays well below a full scan.
    assert 0 < len(measured) <= view._GEOMETRY_BATCH_PAGES + 6
    assert len(view._geometry_pending) < pending_before
    assert len(view._geometry_pending) >= pending_before - view._GEOMETRY_BATCH_PAGES - 6


def test_search_and_highlight_indexes_follow_page_and_survive_clear(view):
    view._page_tops = [12, 900]
    view._page_lefts = [24, 24]
    view._page_pix = [(600, 800), (600, 800)]
    view._scale = 1.0
    first = PdfHighlight.new(page=0, rects=[Rect(10, 10, 80, 16)], text="alpha")
    second = PdfHighlight.new(page=1, rects=[Rect(10, 10, 80, 16)], text="beta")
    view.set_highlights([first, second])
    assert [item.id for item in view._highlights_by_page[0]] == [first.id]
    assert [item.id for item in view._highlights_by_page[1]] == [second.id]
    view._search_results = [(0, [QRectF(1, 1, 2, 2)]), (1, [QRectF(3, 3, 2, 2)])]
    view._search_hits_by_page = {0: [(0, view._search_results[0][1])],
                                 1: [(1, view._search_results[1][1])]}
    view.clear_search()
    assert view._search_hits_by_page == {}
    view.set_highlights([])
    assert view._highlights_by_page == {}


def test_retired_document_ready_does_not_relayout_current_file(view, tmp_path, monkeypatch):
    first = make_pdf(tmp_path / "a.pdf", pages=6)
    other = make_pdf(tmp_path / "b.pdf", pages=4)
    assert view.load(first)
    retired = view._doc
    assert view.load(other)
    epoch = view._layout_epoch
    pages = list(view._page_tops)
    monkeypatch.setattr(view, "sender", lambda: retired)
    view._on_status(QPdfDocument.Status.Ready)
    assert view._layout_epoch == epoch
    assert view._page_tops == pages
    assert view.page_count() == 4


def test_page_index_limits_preview_lookup_after_eviction():
    cache = PdfRenderCache(max_bytes=8)
    meta0 = PdfRenderMeta(1, 0, "page", 100, (10, 10))
    meta1 = PdfRenderMeta(1, 1, "preview", 100, (10, 10))
    assert cache.put("p0", "A", 4, meta0)
    assert cache.put("p1", "B", 4, meta1)
    assert cache.best_page_preview(1, 0, 100, (10, 10))[0] == "p0"
    assert cache.items_for_page(1, 1, ("preview",))[0][0] == "p1"
    assert cache.items_for_page(1, 0, ("tile",)) == []
    assert cache.put("p2", "C", 4, PdfRenderMeta(1, 2, "page", 100, (10, 10)))
    # Preview lookup promoted p0, so the unused p1 entry is the eviction victim.
    assert cache.get("p1") is None
    assert cache.best_page_preview(1, 1, 100, (10, 10)) is None
    assert 1 not in cache._keys_by_page
    assert cache.best_page_preview(1, 0, 100, (10, 10))[0] == "p0"
    cache.clear()
    assert cache._keys_by_page == {}


def test_draining_render_session_is_reused_on_rapid_return(qapp, tmp_path):
    from app.pdf_render_scheduler import PdfRenderScheduler, PdfRenderSpec

    first = make_pdf(tmp_path / "first.pdf", pages=3)
    second = make_pdf(tmp_path / "second.pdf", pages=2)
    scheduler = PdfRenderScheduler(reuse_documents=2, max_inflight=2)
    try:
        assert scheduler.begin_document(1, first)
        original = scheduler._sessions_by_generation[1]
        spec = PdfRenderSpec("page", 1, 1, 0, "page", 100, (100, 140))
        scheduler.request(spec)
        scheduler.invalidate()
        assert scheduler.begin_document(2, second)
        scheduler.invalidate()
        assert scheduler.begin_document(3, first)
        rebound = scheduler._sessions_by_generation[3]
        assert rebound is original
        assert rebound.document is original.document
    finally:
        scheduler.shutdown()


def test_incremental_geometry_update_still_matches_full_relayout_after_snapshot(
    view, tmp_path,
):
    path = make_pdf(tmp_path / "mixed.pdf", pages=150)
    other = make_pdf(tmp_path / "other.pdf", pages=5)
    assert view.load(path, restore_page=70)
    while view._geometry_pending:
        view._complete_geometry_batch()
    view.load(other)
    view.load(path, restore_page=70)
    view._page_sizes[80] = QSizeF(500, 640)
    view._geometry_dirty.add(80)
    view._apply_geometry_updates()
    incremental = _layout(view)
    view._relayout()
    assert _layout(view) == incremental
