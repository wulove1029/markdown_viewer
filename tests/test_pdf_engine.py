"""PDF engine contracts: outline, words, links, encryption, clip render."""

from pathlib import Path

from app import pdf_annotation_writer, pdf_embedded_annotations, pdf_engine, pdf_view
from app.pdf_engine import (
    extract_links,
    extract_outline,
    page_size,
    page_words,
    pdf_to_top_left,
    render_clip_png,
    render_page_png,
    top_left_to_pdf,
)
from tests.pdf_fixtures import write_pdf


def test_coordinate_round_trip_uses_page_height():
    pdf = top_left_to_pdf(10, 20, 40, 50, 200)
    assert pdf == (10, 150, 40, 180)
    assert pdf_to_top_left(*pdf, 200) == (10, 20, 40, 50)


def test_outline_links_words_and_clip_render(tmp_path):
    path = tmp_path / "engine.pdf"
    write_pdf(
        path,
        pages=2,
        width=400,
        height=500,
        toc=[(1, "Chapter 1", 1), (2, "Section 1.1", 2)],
        texts=[(0, 40, 60, "See Figure 1", 14), (1, 40, 80, "Figure 1. Apparatus", 14)],
        annots=[
            {
                "subtype": "Link",
                "page": 0,
                "rect": (40, 50, 140, 70),
            }
        ],
    )
    # Link annotations need a destination; extraction still reports geometry.
    assert extract_outline(path) == [
        (1, "Chapter 1", 0),
        (2, "Section 1.1", 1),
    ]
    words = page_words(path, 0)
    assert [item[0] for item in words][:3] == ["See", "Figure", "1"]
    assert words[0][2] < 70  # top-left y near the inserted baseline
    assert page_size(path, 0) == (400.0, 500.0)
    png = render_clip_png(path, 1, (0, 60, 400, 140), zoom=1.0)
    assert png is not None and png.startswith(b"\x89PNG")
    full = render_page_png(path, 0, scale=0.5)
    assert full is not None and full.startswith(b"\x89PNG")
    links = extract_links(path)
    assert links and links[0]["page"] == 0


def test_encrypted_outline_needs_the_password(tmp_path):
    path = tmp_path / "locked.pdf"
    write_pdf(
        path,
        toc=[(1, "Secret", 1)],
        password="secret",
        owner_password="owner-secret",
    )
    assert extract_outline(path) == []
    assert extract_outline(path, "nope") == []
    assert extract_outline(path, "secret") == [(1, "Secret", 0)]


def test_missing_file_degrades_cleanly(tmp_path):
    missing = tmp_path / "nope.pdf"
    assert extract_outline(missing) == []
    assert page_words(missing, 0) == []
    assert render_page_png(missing) is None
    assert extract_links(Path("not-a-pdf.txt")) == []


def test_pdf_consumers_use_the_shared_engine():
    assert pdf_view.extract_pdf_outline is pdf_engine.extract_outline
    assert pdf_embedded_annotations.open_reader is pdf_engine.open_reader
    assert pdf_annotation_writer.pypdf_available is pdf_engine.pypdf_available
    assert pdf_engine.pdfium_available() is True
    assert pdf_engine.pypdf_available() is True
