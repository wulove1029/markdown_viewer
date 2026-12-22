"""Commercial PDF engine: pypdfium2 rendering/text plus pypdf structure.

PDFium is not thread-safe, so every pypdfium2 call goes through ``PDFIUM_LOCK``.
Word boxes and annotation geometry are reported in PDF points with a **top-left
origin** (Qt / the rest of this app). Native PDF user space is bottom-left;
``pdf_to_top_left`` / ``top_left_to_pdf`` convert between the two.

The paged viewer still rasterises through ``PySide6.QtPdf`` (PDFium, LGPL
dynamic link). This module covers outline, links, word boxes, clip renders,
page geometry, and encryption checks.
"""

from __future__ import annotations

import logging
from io import BytesIO
from threading import RLock
from typing import Any

log = logging.getLogger(__name__)

PDFIUM_LOCK = RLock()

try:
    import pypdfium2 as pdfium
except Exception:  # pragma: no cover - optional only if the install is broken
    pdfium = None
    log.warning("pypdfium2 is unavailable", exc_info=True)

try:
    from pypdf import PdfReader
except Exception:  # pragma: no cover
    PdfReader = None
    log.warning("pypdf is unavailable", exc_info=True)


def pdfium_available() -> bool:
    return pdfium is not None


def pypdf_available() -> bool:
    return PdfReader is not None


def pdf_to_top_left(
    x0: float, y0: float, x1: float, y1: float, page_height: float
) -> tuple[float, float, float, float]:
    """Convert a PDF bottom-left box to top-left (x0, y0, x1, y1)."""
    top = float(page_height) - float(y1)
    bottom = float(page_height) - float(y0)
    return (float(x0), top, float(x1), bottom)


def top_left_to_pdf(
    x0: float, y0: float, x1: float, y1: float, page_height: float
) -> tuple[float, float, float, float]:
    """Convert a top-left box to PDF bottom-left (left, bottom, right, top)."""
    pdf_top = float(page_height) - float(y0)
    pdf_bottom = float(page_height) - float(y1)
    return (float(x0), pdf_bottom, float(x1), pdf_top)


def _as_bytes_or_path(source) -> str | bytes:
    if isinstance(source, (bytes, bytearray)):
        return bytes(source)
    return str(source)


def open_reader(source, password: str = ""):
    """Open a pypdf reader, authenticating *password* when needed.

    Returns ``None`` when the file cannot be read or the password is wrong.
    """
    if PdfReader is None or source is None:
        return None
    try:
        if isinstance(source, (bytes, bytearray)):
            reader = PdfReader(BytesIO(bytes(source)))
        else:
            reader = PdfReader(str(source))
        if reader.is_encrypted:
            status = reader.decrypt(password or "")
            if not status:
                return None
        return reader
    except Exception:
        log.debug("pypdf failed to open %s", source, exc_info=True)
        return None


def encryption_state(source) -> tuple[bool, bool]:
    """Return ``(is_encrypted, needs_password)`` without raising."""
    if PdfReader is None or source is None:
        return False, False
    try:
        if isinstance(source, (bytes, bytearray)):
            reader = PdfReader(BytesIO(bytes(source)))
        else:
            reader = PdfReader(str(source))
        if not reader.is_encrypted:
            return False, False
        # Empty user password: owner-restricted files still open.
        if reader.decrypt(""):
            return True, False
        return True, True
    except Exception:
        return False, False


def open_pdfium(source, password: str = ""):
    """Open a pypdfium2 document. Caller must close it and hold ``PDFIUM_LOCK``."""
    if pdfium is None or source is None:
        return None
    try:
        return pdfium.PdfDocument(_as_bytes_or_path(source), password=password or None)
    except Exception:
        log.debug("pypdfium2 failed to open %s", source, exc_info=True)
        return None


def page_geometry(page) -> dict[str, Any]:
    """MediaBox, CropBox, rotation, and the size the viewer lays out."""
    media = tuple(float(v) for v in page.get_mediabox())
    crop = tuple(float(v) for v in page.get_cropbox())
    width, height = page.get_size()
    return {
        "mediabox": media,
        "cropbox": crop,
        "rotation": int(page.get_rotation() or 0),
        "width": float(width),
        "height": float(height),
    }


def _page_height(page) -> float:
    crop = page.get_cropbox()
    return float(crop[3] - crop[1]) if crop else float(page.get_height())


def words_from_pdfium_page(page) -> list[tuple[str, float, float, float, float]]:
    """Word boxes in top-left PDF points: ``(text, x0, y0, x1, y1)``."""
    height = _page_height(page)
    textpage = page.get_textpage()
    try:
        words: list[tuple[str, float, float, float, float]] = []
        chars: list[tuple[str, tuple[float, float, float, float]]] = []

        def flush() -> None:
            if not chars:
                return
            text = "".join(item[0] for item in chars).strip()
            if text:
                x0 = min(item[1][0] for item in chars)
                y0 = min(item[1][1] for item in chars)
                x1 = max(item[1][2] for item in chars)
                y1 = max(item[1][3] for item in chars)
                words.append((text, x0, y0, x1, y1))
            chars.clear()

        for index in range(textpage.count_chars()):
            glyph = textpage.get_text_range(index, 1)
            if not glyph or glyph.isspace():
                flush()
                continue
            left, bottom, right, top = textpage.get_charbox(index)
            box = pdf_to_top_left(left, bottom, right, top, height)
            chars.append((glyph, box))
        flush()
        return words
    finally:
        textpage.close()


def page_words(path, page: int, password: str = "") -> list[tuple[str, float, float, float, float]]:
    if not path or page < 0:
        return []
    with PDFIUM_LOCK:
        document = open_pdfium(path, password)
        if document is None:
            return []
        try:
            if page >= len(document):
                return []
            pdf_page = document[page]
            try:
                return words_from_pdfium_page(pdf_page)
            finally:
                pdf_page.close()
        finally:
            document.close()


def text_in_box(
    path, page: int, box: tuple[float, float, float, float], password: str = ""
) -> str:
    """Text inside a top-left box ``(x, y, w, h)``."""
    if not path or page < 0:
        return ""
    x, y, w, h = box
    with PDFIUM_LOCK:
        document = open_pdfium(path, password)
        if document is None:
            return ""
        try:
            if page >= len(document):
                return ""
            pdf_page = document[page]
            try:
                height = _page_height(pdf_page)
                left, bottom, right, top = top_left_to_pdf(x, y, x + w, y + h, height)
                textpage = pdf_page.get_textpage()
                try:
                    return str(textpage.get_text_bounded(left, bottom, right, top) or "")
                finally:
                    textpage.close()
            finally:
                pdf_page.close()
        finally:
            document.close()


def _bitmap_png(bitmap, dpi: int | None = None) -> bytes:
    image = bitmap.to_pil()
    buffer = BytesIO()
    save_kw: dict[str, Any] = {"format": "PNG"}
    if dpi:
        save_kw["dpi"] = (dpi, dpi)
    image.save(buffer, **save_kw)
    return buffer.getvalue()


def render_page_png(
    source,
    page: int = 0,
    *,
    scale: float = 1.0,
    password: str = "",
    dpi: int | None = None,
) -> bytes | None:
    with PDFIUM_LOCK:
        document = open_pdfium(source, password)
        if document is None:
            return None
        try:
            if page < 0 or page >= len(document):
                return None
            pdf_page = document[page]
            try:
                bitmap = pdf_page.render(scale=scale, rotation=0)
                try:
                    return _bitmap_png(bitmap, dpi=dpi)
                finally:
                    bitmap.close()
            finally:
                pdf_page.close()
        finally:
            document.close()


def render_clip_png(
    path,
    page: int,
    clip: tuple[float, float, float, float],
    *,
    zoom: float = 1.0,
    password: str = "",
) -> bytes | None:
    """Render a top-left clip ``(x0, y0, x1, y1)`` to PNG bytes."""
    if not path or page < 0:
        return None
    with PDFIUM_LOCK:
        document = open_pdfium(path, password)
        if document is None:
            return None
        try:
            if page >= len(document):
                return None
            pdf_page = document[page]
            try:
                width, height = pdf_page.get_size()
                x0, y0, x1, y1 = clip
                crop = (
                    max(0.0, float(x0)),
                    max(0.0, float(height) - float(y1)),
                    max(0.0, float(width) - float(x1)),
                    max(0.0, float(y0)),
                )
                bitmap = pdf_page.render(scale=zoom, rotation=0, crop=crop)
                try:
                    return _bitmap_png(bitmap)
                finally:
                    bitmap.close()
            finally:
                pdf_page.close()
        finally:
            document.close()


def _flatten_outline(reader, items, level: int = 1) -> list[tuple[int, str, int]]:
    entries: list[tuple[int, str, int]] = []
    index = 0
    sequence = list(items or [])
    while index < len(sequence):
        item = sequence[index]
        if isinstance(item, list):
            index += 1
            continue
        title = str(getattr(item, "title", None) or item.get("/Title") or "").strip()
        try:
            page = reader.get_destination_page_number(item)
        except Exception:
            page = 0
        if page is None:
            page = 0
        entries.append((max(1, int(level)), title, max(0, int(page))))
        if index + 1 < len(sequence) and isinstance(sequence[index + 1], list):
            entries.extend(_flatten_outline(reader, sequence[index + 1], level + 1))
            index += 2
        else:
            index += 1
    return entries


def extract_outline(path, password: str = "") -> list[tuple[int, str, int]]:
    """Return ``[(level, title, page0), ...]`` from PDF bookmarks."""
    reader = open_reader(path, password)
    if reader is None:
        return []
    try:
        return _flatten_outline(reader, reader.outline)
    except Exception:
        return []


def _destination_page(reader, dest) -> int | None:
    if dest is None:
        return None
    try:
        page = reader.get_destination_page_number(dest)
        if page is not None:
            return int(page)
    except Exception:
        pass
    if isinstance(dest, (list, tuple)) and dest:
        first = dest[0]
        try:
            return int(reader.get_page_number(first))
        except Exception:
            try:
                return int(first)
            except (TypeError, ValueError):
                return None
    return None


def extract_links(path, password: str = "") -> list[dict[str, Any]]:
    """Internal and URI link annotations, geometry in top-left points."""
    reader = open_reader(path, password)
    if reader is None:
        return []
    links: list[dict[str, Any]] = []
    try:
        for page_index, page in enumerate(reader.pages):
            annots = page.get("/Annots") or []
            media = page.mediabox
            height = float(media.top) - float(media.bottom)
            for annot_ref in annots:
                try:
                    annot = annot_ref.get_object()
                except Exception:
                    continue
                if str(annot.get("/Subtype") or "") != "/Link":
                    continue
                rect = annot.get("/Rect") or [0, 0, 0, 0]
                x0, y0, x1, y1 = (float(v) for v in list(rect)[:4])
                tl = pdf_to_top_left(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1), height)
                action = annot.get("/A")
                dest = annot.get("/Dest")
                uri = ""
                target_page = None
                if action is not None:
                    try:
                        action = action.get_object()
                    except Exception:
                        action = None
                if action is not None:
                    kind = str(action.get("/S") or "")
                    if kind == "/URI":
                        uri = str(action.get("/URI") or "")
                    elif kind == "/GoTo":
                        dest = action.get("/D")
                if dest is not None:
                    target_page = _destination_page(reader, dest)
                links.append(
                    {
                        "page": page_index,
                        "rect": (tl[0], tl[1], tl[2] - tl[0], tl[3] - tl[1]),
                        "uri": uri,
                        "target_page": target_page,
                    }
                )
    except Exception:
        log.debug("Failed to extract links from %s", path, exc_info=True)
        return []
    return links


def document_page_count(path, password: str = "") -> int:
    reader = open_reader(path, password)
    if reader is None:
        return 0
    try:
        return len(reader.pages)
    except Exception:
        return 0


def page_size(path, page: int = 0, password: str = "") -> tuple[float, float] | None:
    with PDFIUM_LOCK:
        document = open_pdfium(path, password)
        if document is None:
            return None
        try:
            if page < 0 or page >= len(document):
                return None
            pdf_page = document[page]
            try:
                width, height = pdf_page.get_size()
                return float(width), float(height)
            finally:
                pdf_page.close()
        finally:
            document.close()


def render_thumbnail_png(
    path, page: int, *, max_width: int = 96, password: str = ""
) -> bytes | None:
    size = page_size(path, page, password)
    if size is None:
        return None
    width, _height = size
    scale = max_width / max(1.0, width)
    return render_page_png(path, page, scale=scale, password=password)
