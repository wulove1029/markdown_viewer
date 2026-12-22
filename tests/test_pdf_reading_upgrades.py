"""Wave 4.2A PDF reading upgrades: night mode, ruler, thumbnails, layout, smart jump."""


import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QColor, QImage, QKeyEvent
from PySide6.QtWidgets import QApplication

from app.pdf_jump_preview import PdfJumpPreview
from app.pdf_night import (
    apply_night_composition,
    next_night_mode,
    recolor_image,
    remap_rgb,
)
from app.pdf_page_transform import (
    PageFrame,
    crop_from_content_bounds,
    detect_margin_crop,
    display_point_size,
    display_point_to_page,
    layout_document,
    page_point_to_display,
    page_rect_to_display,
    screen_rect,
    spread_rows,
)
from app.pdf_reading_prefs import (
    load_pdf_reading_prefs,
    override_pdf_reading_settings,
    save_pdf_reading_prefs,
)
from app.pdf_ruler import ruler_geometry, step_ruler
from app.pdf_smart_jump import (
    TextWord,
    index_targets,
    page_words,
    parse_reference_words,
    place_preview,
    reference_at,
    render_target_png,
    resolve_reference,
    scan_document_targets,
    should_preview,
)
from app.pdf_thumbnails import PdfThumbnailSidebar, visible_thumbnail_indexes
from app.pdf_view import PdfView

pymupdf = pytest.importorskip("pymupdf")


def _word(text, x, y, w=None, h=10):
    width = len(text) * 6 if w is None else w
    return TextWord(text, x, y, x + width, y + h)


def test_rotation_and_crop_round_trip_keeps_search_rects():
    frame = PageFrame(200, 100, 90, (20, 10, 180, 90))
    assert frame.display_size() == (80, 160)
    point = page_point_to_display(frame, 40, 30)
    back = display_point_to_page(frame, *point)
    assert back == pytest.approx((40, 30))
    rect = page_rect_to_display(frame, 40, 30, 20, 10)
    # 90° clockwise: width and height swap, and the box stays inside the display.
    assert rect[2] == pytest.approx(10)
    assert rect[3] == pytest.approx(20)
    screen = screen_rect(frame, 12, 24, 2.0, 0, 0, 40, 30, 20, 10)
    assert screen[2] == pytest.approx(20)
    assert screen[3] == pytest.approx(40)
    for rotation in (0, 90, 180, 270):
        rotated = PageFrame(200, 100, rotation, (10, 5, 190, 95))
        for x, y in ((10, 5), (100, 50), (189, 94)):
            shown = page_point_to_display(rotated, x, y)
            assert display_point_to_page(rotated, *shown) == pytest.approx((x, y))


def test_identity_transform_leaves_page_coordinates_unchanged():
    frame = PageFrame(300, 400)
    assert frame.identity
    assert page_rect_to_display(frame, 8, 9, 10, 11) == (8, 9, 10, 11)
    assert display_point_to_page(frame, 8, 9) == (8, 9)
    assert display_point_size(300, 400) == (300, 400)


def test_dual_page_rows_keep_the_cover_and_the_odd_last_page():
    assert spread_rows(1, True) == [(0,)]
    assert spread_rows(5, True, True) == [(0,), (1, 2), (3, 4)]
    assert spread_rows(4, True, False) == [(0, 1), (2, 3)]
    assert spread_rows(4, False) == [(0,), (1,), (2,), (3,)]
    layout = layout_document(
        [(100, 140)] * 5,
        scale=1.0,
        viewport_width=400,
        margin=12,
        spacing=12,
        dual=True,
        cover_alone=True,
    )
    assert layout.tops[1] == layout.tops[2]
    assert layout.lefts[1] < layout.lefts[2]
    assert layout.tops[3] == layout.tops[4]
    assert layout.tops[0] < layout.tops[1]
    assert layout.tops[4] < layout.content_height


def test_margin_crop_trims_white_border_and_ignores_blank_pages():
    grid = [[255] * 10 for _ in range(8)]
    for y in range(2, 6):
        for x in range(3, 8):
            grid[y][x] = 20
    box = detect_margin_crop(grid, pad=0)
    assert box == (3, 2, 8, 6)
    assert detect_margin_crop([[255] * 4 for _ in range(4)]) is None
    crop = crop_from_content_bounds(200, 300, (40, 50, 80, 100), margin=10)
    assert crop == (30, 40, 130, 160)


def test_night_mode_pixel_remap_and_image_preserve():
    assert remap_rgb(255, 255, 255, "off") == (255, 255, 255)
    assert remap_rgb(255, 255, 255, "inverted") == (0, 0, 0)
    assert remap_rgb(0, 0, 0, "inverted") == (255, 255, 255)
    warm = remap_rgb(0, 0, 0, "warm")
    assert warm[0] == 255
    assert warm[2] < warm[0]
    # Saturated red is an image colour and stays put in preserve mode.
    assert remap_rgb(220, 20, 20, "inverted_preserve") == (220, 20, 20)
    assert remap_rgb(220, 20, 20, "inverted") == (35, 235, 235)
    assert remap_rgb(250, 250, 250, "warm_preserve")[2] < 250
    assert next_night_mode("warm_preserve") == "off"

    image = QImage(2, 1, QImage.Format.Format_ARGB32)
    image.setPixelColor(0, 0, QColor(255, 255, 255))
    image.setPixelColor(1, 0, QColor(200, 30, 30))
    inverted = recolor_image(image, "inverted")
    assert inverted.pixelColor(0, 0).red() == 0
    preserved = recolor_image(image, "inverted_preserve")
    assert preserved.pixelColor(0, 0) == QColor(0, 0, 0)
    assert preserved.pixelColor(1, 0).red() == 200
    composed = apply_night_composition(image, "inverted")
    assert composed.pixelColor(0, 0).red() < 10


def test_reading_ruler_geometry_matches_preview_steps():
    top, height = ruler_geometry(40, 28, 200)
    assert height == 28
    assert top == 26
    stepped, _ = step_ruler(top, 1, 28, 200, height)
    assert stepped == 54
    clamped, _ = ruler_geometry(0, 28, 200)
    assert clamped == 0


def test_thumbnail_window_stays_bounded_for_large_documents():
    visible = visible_thumbnail_indexes(148 * 40, 600, 3000)
    assert visible[0] >= 38
    assert visible[-1] <= 46
    assert len(visible) < 20
    assert visible_thumbnail_indexes(0, 400, 0) == []


def test_smart_jump_parses_references_and_resolves_targets():
    body = [
        _word("See", 10, 20),
        _word("Figure", 40, 20),
        _word("1", 90, 20),
        _word("and", 110, 20),
        _word("Table", 140, 20),
        _word("2", 180, 20),
        _word("[12]", 200, 20, w=24),
        _word("Eq.", 10, 40),
        _word("(3)", 40, 40),
        _word("Section", 80, 40),
        _word("2.1", 130, 40),
    ]
    hits = parse_reference_words(body, 0)
    kinds = {(hit.kind, hit.label) for hit in hits}
    assert ("figure", "1") in kinds
    assert ("table", "2") in kinds
    assert ("citation", "12") in kinds
    assert ("equation", "3") in kinds
    assert ("section", "2.1") in kinds
    figure_hit = next(hit for hit in hits if hit.kind == "figure")
    assert reference_at(hits, figure_hit.x + 1, figure_hit.y + 1) == figure_hit

    captions = [
        [_word("Figure", 20, 80), _word("1.", 70, 80), _word("Circuit", 90, 80)],
        [_word("Table", 20, 60), _word("2", 70, 60), _word("Results", 90, 60)],
        [_word("[12]", 20, 400, w=24), _word("Smith", 50, 400)],
        [_word("(3)", 20, 120), _word("energy", 50, 120)],
        [_word("2.1", 20, 30), _word("Method", 50, 30)],
    ]
    index = index_targets([body, *captions])
    target = resolve_reference(figure_hit, index)
    assert target is not None
    assert target.page == 1
    assert should_preview(figure_hit, target)
    caption_hit = parse_reference_words(captions[0], 1)[0]
    caption_target = resolve_reference(caption_hit, index)
    assert caption_target is not None
    assert not should_preview(caption_hit, caption_target)
    left, top = place_preview(10, 10, 200, 120, 300, 200)
    assert left >= 8 and top >= 8


def test_smart_jump_scan_and_preview_use_pymupdf(tmp_path):
    path = tmp_path / "refs.pdf"
    document = pymupdf.open()
    first = document.new_page(width=400, height=500)
    first.insert_text((40, 60), "See Figure 1 and [7]", fontsize=14)
    second = document.new_page(width=400, height=500)
    second.insert_text((40, 80), "Figure 1. Apparatus", fontsize=14)
    second.insert_text((40, 420), "[7] Prior work", fontsize=14)
    document.save(path)
    document.close()

    targets = scan_document_targets(path)
    assert targets[("figure", "1")].page == 1
    assert targets[("citation", "7")].page == 1
    words = page_words(path, 0)
    hits = parse_reference_words(words, 0)
    figure = next(hit for hit in hits if hit.kind == "figure")
    resolved = resolve_reference(figure, targets)
    assert resolved is not None and resolved.page == 1
    png = render_target_png(path, resolved.page, resolved.y)
    assert png is not None and png.startswith(b"\x89PNG")


def test_smart_jump_scan_stops_when_cancelled(tmp_path):
    from threading import Event

    path = tmp_path / "cancel.pdf"
    document = pymupdf.open()
    page = document.new_page(width=300, height=400)
    page.insert_text((40, 60), "Figure 1. Apparatus", fontsize=14)
    document.save(path)
    document.close()
    cancel = Event()
    cancel.set()
    assert scan_document_targets(path, cancel=cancel) == {}


def test_smart_jump_falls_back_when_pymupdf_missing(monkeypatch, tmp_path):
    monkeypatch.setattr("app.pdf_smart_jump.load_pymupdf", lambda: None)
    assert scan_document_targets(tmp_path / "missing.pdf") == {}
    assert page_words(tmp_path / "missing.pdf", 0) == []
    assert render_target_png(tmp_path / "missing.pdf", 0, 10) is None


def test_pdf_reading_prefs_roundtrip(tmp_path):
    store = QSettings(str(tmp_path / "pdf.ini"), QSettings.Format.IniFormat)
    with override_pdf_reading_settings(store):
        prefs = load_pdf_reading_prefs()
        assert prefs.night_mode == "off"
        assert prefs.ruler is False
        save_pdf_reading_prefs(
            prefs.__class__(
                night_mode="warm",
                ruler=True,
                thumbnails=True,
                dual_page=True,
                rotation=90,
                crop_margins=True,
                smart_jump=True,
            )
        )
        loaded = load_pdf_reading_prefs()
        assert loaded.night_mode == "warm"
        assert loaded.ruler and loaded.dual_page and loaded.rotation == 90
        assert loaded.crop_margins and loaded.thumbnails and loaded.smart_jump


@pytest.fixture
def reading_pdf(tmp_path):
    path = tmp_path / "view.pdf"
    document = pymupdf.open()
    for index in range(4):
        page = document.new_page(width=300, height=400)
        page.insert_text((36, 48), f"Page {index + 1} Figure 1", fontsize=16)
        page.draw_rect((20, 20, 280, 380), color=(0, 0, 0), width=1)
    document.save(path)
    document.close()
    return path


def test_pdf_view_ruler_night_layout_and_thumbnails(qapp, reading_pdf, tmp_path):
    store = QSettings(str(tmp_path / "view.ini"), QSettings.Format.IniFormat)
    with override_pdf_reading_settings(store):
        view = PdfView()
        view.resize(720, 520)
        view.show()
        assert view.load(reading_pdf)
        qapp.processEvents()

        view.toggle_reading_ruler(True)
        assert view.reading_ruler_enabled()
        before = view.ruler_band()[0]
        event = QKeyEvent(
            QKeyEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier
        )
        QApplication.sendEvent(view, event)
        assert view.ruler_band()[0] > before
        view.viewport().grab()

        view.set_night_mode("inverted")
        assert view.night_mode() == "inverted"
        view.viewport().grab()

        view.set_page_rotation(90)
        assert view.page_rotation() == 90
        assert view._page_pix[0][0] > view._page_pix[0][1]
        view.set_crop_margins(True)
        view.set_page_crop(0, (20, 20, 280, 380))
        frame = view._frame(0)
        shown = page_rect_to_display(frame, 40, 40, 30, 12)
        screen = view._page_rect_to_screen(0, 40, 40, 30, 12, 0, 0)
        assert screen.width() == pytest.approx(shown[2] * view._scale, abs=1.5)
        point = view._point_on_page(
            0,
            QPoint(int(screen.x() + screen.width() / 2), int(screen.y() + screen.height() / 2)),
        )
        assert point.x() == pytest.approx(55, abs=3)
        assert point.y() == pytest.approx(46, abs=3)

        view.set_page_rotation(0)
        view.set_crop_margins(False)
        view.set_dual_page(True)
        assert view.dual_page()
        assert view._page_tops[1] == view._page_tops[2]
        assert view._page_lefts[1] < view._page_lefts[2]
        view.jump_to_page(2)
        qapp.processEvents()
        assert view.current_page() in {1, 2}

        view.set_thumbnails_visible(True)
        assert view.thumbnails_visible()
        assert view._thumbs.isVisible()
        visible = view._thumbs.visible_pages()
        assert visible
        assert len(visible) <= view.page_count()
        view._thumbs.page_activated.emit(3)
        qapp.processEvents()
        assert view.current_page() == 3

        preview = PdfJumpPreview(view.viewport())
        preview.show_target("圖 1 · 第 2 頁", None, "測試預覽")
        assert preview.isVisible()
        escape = QKeyEvent(
            QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
        )
        QApplication.sendEvent(preview, escape)
        assert not preview.isVisible()

        sidebar = PdfThumbnailSidebar()
        sidebar.resize(132, 400)
        sidebar.set_page_count(3000)
        sidebar.show()
        qapp.processEvents()
        assert len(sidebar.visible_pages()) < 30
        sidebar.close()

        view.close()
        view.deleteLater()
        qapp.processEvents()


def test_jump_preview_widget_dismiss_and_jump(qapp):
    preview = PdfJumpPreview()
    jumped = []
    preview.jump_requested.connect(lambda: jumped.append(True))
    preview.show_target("文獻 12 · 第 4 頁", None)
    assert preview.isVisible()
    preview._jump.click()
    assert jumped == [True]
    preview.dismiss()
    assert not preview.isVisible()
    preview.close()
