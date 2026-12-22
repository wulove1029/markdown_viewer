"""Read-only extraction of Adobe-style annotations embedded inside a PDF.

This is a **different** feature from ``pdf_notes.py`` / ``pdf_highlights.py``:
those store the app's own page notes and text highlights in sidecar JSON files
next to the PDF. This module instead reads annotations that already live
*inside* the PDF file itself — the kind Adobe Acrobat (or any other PDF editor)
writes directly into the document (Text/sticky notes, Highlight, FreeText,
Underline, StrikeOut, Squiggly, Square, Circle, Line, Polygon, Ink, ...). The
PDF is opened read-only and is never modified, saved, or incrementally updated.

Pure data layer: no Qt here, so it is testable without constructing a widget.
pypdf reads the annotation dictionaries; pypdfium2 supplies the marked-up page
text under QuadPoints.

Geometry is reported in **PDF page points with a top-left origin**, the same
convention ``pdf_highlights.Rect`` uses, so ``PdfView`` can project it with the
existing page-rect transform and paint the annotations itself. The app never
relies on PDFium's own annotation rasteriser: Acrobat does not paint reply
icons on the page at all, and PDFium scales a ``/NoZoom`` sticky-note icon with
the zoom level, which is exactly the "giant purple square" artefact this
overlay replaces.
"""

from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass, field

from .pdf_engine import open_reader, pdf_to_top_left, text_in_box

logger = logging.getLogger(__name__)

# Annotation subtypes worth surfacing to a reader. Popup/Link/Widget are
# excluded: a Popup's note text lives in its *parent* annotation's contents.
TEXT_MARKUP_TYPES = {"Highlight", "Underline", "StrikeOut", "Squiggly"}
SHAPE_TYPES = {"Square", "Circle", "Line", "Polygon", "PolyLine", "Ink"}
_INTERESTING_TYPES = (
    {"Text", "FreeText"} | TEXT_MARKUP_TYPES | SHAPE_TYPES
)

_TAG_RE = re.compile(r"<[^>]*>")
_WS_RE = re.compile(r"[ \t\r\f\v]+")


@dataclass
class EmbeddedAnnotation:
    """One Acrobat-style annotation embedded inside a PDF page.

    ``rect`` is (x, y, w, h) in PDF page-point coordinates, top-left origin —
    the same convention ``pdf_highlights.Rect`` uses, so a caller can hand it
    straight to ``PdfView.reveal``. ``quads`` holds one (x, y, w, h) box per
    highlighted line/word when the underlying annotation exposes QuadPoints
    (Highlight/Underline/StrikeOut/Squiggly do); otherwise empty.

    ``vertices`` carries raw (x, y) points for Line/Polygon/PolyLine, and
    ``ink`` a list of stroke point-lists for Ink. ``in_reply_to`` is the xref
    of the annotation this one replies to (Acrobat's ``/IRT``) or ``None`` for
    a top-level annotation; the panel uses it to build discussion threads and
    the view uses it to keep reply icons off the page, exactly like Acrobat.
    """

    page: int
    kind: str
    author: str = ""
    modified: str = ""
    content: str = ""
    rect: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    quads: list[tuple[float, float, float, float]] = field(default_factory=list)
    color: str | None = None
    xref: int = 0
    in_reply_to: int | None = None
    opacity: float = 1.0
    subject: str = ""
    marked_text: str = ""
    icon: str = ""
    vertices: list[tuple[float, float]] = field(default_factory=list)
    ink: list[list[tuple[float, float]]] = field(default_factory=list)
    # Acrobat's /Popup companion object: whether the author left the note card
    # open, and where they parked it (page points, top-left origin). Acrobat
    # shows such a card on open, so the app does too.
    popup_open: bool = False
    popup_rect: tuple[float, float, float, float] | None = None

    @property
    def is_reply(self) -> bool:
        return self.in_reply_to is not None

    @property
    def note_text(self) -> str:
        """The annotation's own note text, never the underlying page text."""
        return "" if self.content == self.marked_text else self.content


def _page_height(page) -> float:
    box = page.cropbox if getattr(page, "cropbox", None) is not None else page.mediabox
    return float(box.top) - float(box.bottom)


def _rect_from_pdf(rect, page_height: float) -> tuple[float, float, float, float]:
    values = [float(v) for v in list(rect)[:4]]
    x0, y0, x1, y1 = min(values[0], values[2]), min(values[1], values[3]), max(
        values[0], values[2]
    ), max(values[1], values[3])
    tl = pdf_to_top_left(x0, y0, x1, y1, page_height)
    return (tl[0], tl[1], tl[2] - tl[0], tl[3] - tl[1])


def _point_from_pdf(x: float, y: float, page_height: float) -> tuple[float, float]:
    return (float(x), float(page_height) - float(y))


def _quads_from_quadpoints(raw, page_height: float) -> list[tuple[float, float, float, float]]:
    if not raw:
        return []
    try:
        values = [float(v) for v in list(raw)]
    except (TypeError, ValueError):
        return []
    quads = []
    for i in range(0, len(values) - 7, 8):
        xs = values[i:i + 8:2]
        ys = values[i + 1:i + 8:2]
        tl = pdf_to_top_left(min(xs), min(ys), max(xs), max(ys), page_height)
        quads.append((tl[0], tl[1], tl[2] - tl[0], tl[3] - tl[1]))
    return quads


def _pairs(raw, page_height: float) -> list[tuple[float, float]]:
    if not raw:
        return []
    try:
        values = [float(v) for v in list(raw)]
    except (TypeError, ValueError):
        return []
    points = []
    for i in range(0, len(values) - 1, 2):
        points.append(_point_from_pdf(values[i], values[i + 1], page_height))
    return points


def _color_hex(annot) -> str | None:
    raw = annot.get("/C")
    if not raw:
        return None
    try:
        values = [float(c) for c in list(raw)]
    except (TypeError, ValueError):
        return None
    if len(values) == 1:
        values = values * 3
    if len(values) < 3:
        return None
    r, g, b = (max(0.0, min(1.0, float(c))) for c in values[:3])
    return "#{:02x}{:02x}{:02x}".format(round(r * 255), round(g * 255), round(b * 255))


def _opacity(annot) -> float:
    try:
        value = float(annot.get("/CA"))
    except (TypeError, ValueError):
        return 1.0
    if value < 0.0:
        return 1.0
    return max(0.0, min(1.0, value))


def _pdf_text(value) -> str:
    if value is None:
        return ""
    try:
        resolved = value.get_object() if hasattr(value, "get_object") else value
    except Exception:
        resolved = value
    return str(resolved or "").strip()


def _rich_text_to_plain(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    text = re.sub(r"(?i)<\s*/\s*p\s*>|<\s*br\s*/?\s*>", "\n", text)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    text = _WS_RE.sub(" ", text)
    return "\n".join(line.strip() for line in text.splitlines()).strip()


def _indirect_id(value) -> int | None:
    if value is None:
        return None
    ident = getattr(value, "idnum", None)
    if ident:
        return int(ident)
    try:
        resolved = value.get_object() if hasattr(value, "get_object") else value
        ident = getattr(getattr(resolved, "indirect_reference", None), "idnum", None)
        return int(ident) if ident else None
    except Exception:
        return None


def _popup_state(annot, page_height: float):
    popup = annot.get("/Popup")
    if popup is None:
        return False, None, ""
    try:
        popup_obj = popup.get_object()
    except Exception:
        return False, None, ""
    is_open = str(popup_obj.get("/Open") or "").strip().lower() in {"true", "/true"}
    if popup_obj.get("/Open") is True:
        is_open = True
    contents = _pdf_text(popup_obj.get("/Contents"))
    raw = popup_obj.get("/Rect")
    if not raw:
        return is_open, None, contents
    try:
        rect = _rect_from_pdf(raw, page_height)
    except Exception:
        return is_open, None, contents
    return is_open, rect, contents


def _marked_text(path, page_index, password, quads, rect) -> str:
    pieces: list[str] = []
    try:
        boxes = quads or ([rect] if rect[2] > 0 and rect[3] > 0 else [])
        for x, y, w, h in boxes:
            inset = min(h * 0.2, 2.0) if h > 0 else 0.0
            chunk = text_in_box(
                path, page_index, (x, y + inset, w, max(0.0, h - 2 * inset)), password
            )
            chunk = str(chunk or "").strip()
            if chunk:
                pieces.append(chunk)
    except Exception:
        return ""
    return " ".join(p for p in pieces if p).strip()


def _resolve_content(path, page_index, password, annot, type_name, quads, rect, popup_contents):
    content = _pdf_text(annot.get("/Contents"))
    if not content:
        content = _rich_text_to_plain(_pdf_text(annot.get("/RC")))
    if not content:
        content = popup_contents.strip()
    marked = ""
    if type_name in TEXT_MARKUP_TYPES:
        marked = _marked_text(path, page_index, password, quads, rect)
    if not content:
        content = marked
    return content, marked


def _extract_one(path, password, page, page_index, annot_ref) -> EmbeddedAnnotation | None:
    try:
        annot = annot_ref.get_object()
    except Exception:
        return None
    subtype = str(annot.get("/Subtype") or "").lstrip("/")
    if subtype not in _INTERESTING_TYPES:
        return None
    page_height = _page_height(page)
    try:
        rect = _rect_from_pdf(annot.get("/Rect") or [0, 0, 0, 0], page_height)
    except Exception:
        rect = (0.0, 0.0, 0.0, 0.0)

    quads: list[tuple[float, float, float, float]] = []
    vertices: list[tuple[float, float]] = []
    ink: list[list[tuple[float, float]]] = []
    if subtype == "Ink":
        for stroke in annot.get("/InkList") or []:
            stroke_points = _pairs(stroke, page_height)
            if len(stroke_points) >= 2:
                ink.append(stroke_points)
    elif subtype in TEXT_MARKUP_TYPES:
        quads = _quads_from_quadpoints(annot.get("/QuadPoints"), page_height)
    elif subtype == "Line":
        vertices = _pairs(annot.get("/L"), page_height)
    elif subtype in {"Polygon", "PolyLine"}:
        vertices = _pairs(annot.get("/Vertices"), page_height)

    xref = int(getattr(annot_ref, "idnum", 0) or 0)
    popup_open, popup_rect, popup_contents = _popup_state(annot, page_height)
    content, marked = _resolve_content(
        path, page_index, password, annot, subtype, quads, rect, popup_contents
    )
    irt = _indirect_id(annot.get("/IRT"))
    return EmbeddedAnnotation(
        page=page_index,
        kind=subtype,
        author=_pdf_text(annot.get("/T")),
        modified=_pdf_text(annot.get("/M")),
        content=content,
        rect=rect,
        quads=quads,
        color=_color_hex(annot),
        xref=xref,
        in_reply_to=irt if irt else None,
        opacity=_opacity(annot),
        subject=_pdf_text(annot.get("/Subj")),
        marked_text=marked,
        icon=_pdf_text(annot.get("/Name")).lstrip("/"),
        vertices=vertices,
        ink=ink,
        popup_open=popup_open,
        popup_rect=popup_rect,
    )


def extract_embedded_annotations(path, password: str = "") -> list[EmbeddedAnnotation]:
    """Return every embedded annotation in *path*, in page/document order.

    Never raises: an encrypted file with the wrong/no password, a corrupted or
    non-PDF file, or a missing PDF engine all degrade to an empty list.
    The file is opened read-only; nothing is ever written back to it.
    """
    if not path:
        return []
    results: list[EmbeddedAnnotation] = []
    try:
        reader = open_reader(path, password)
        if reader is None:
            return []
        for page_index, page in enumerate(reader.pages):
            annots = page.get("/Annots") or []
            for annot_ref in annots:
                entry = _extract_one(path, password, page, page_index, annot_ref)
                if entry is not None:
                    results.append(entry)
    except Exception:
        logger.debug(
            "Failed to extract embedded annotations from %s", path, exc_info=True
        )
        return []
    return _drop_orphan_reply_links(results)


def _drop_orphan_reply_links(entries: list[EmbeddedAnnotation]):
    """Clear ``in_reply_to`` when the parent is not among the extracted set.

    A reply whose parent was filtered out (an uninteresting subtype, or an
    annotation on another page) must still be listed and drawn on its own,
    never silently hidden as somebody's child.
    """
    known = {e.xref for e in entries if e.xref}
    for entry in entries:
        if entry.in_reply_to is not None and entry.in_reply_to not in known:
            entry.in_reply_to = None
    return entries


def build_annotation_threads(entries):
    """Group annotations into ``(parent, [replies...])`` discussion threads.

    Preserves document order for parents and for the replies inside each
    thread, so the panel can render an Acrobat-like threaded list.
    """
    entries = list(entries or [])
    by_xref = {e.xref: e for e in entries if e.xref}
    replies: dict[int, list] = {}
    threads: list[EmbeddedAnnotation] = []
    for entry in entries:
        parent_xref = entry.in_reply_to
        if parent_xref is not None and parent_xref in by_xref:
            replies.setdefault(parent_xref, []).append(entry)
        else:
            threads.append(entry)
    return [(parent, replies.get(parent.xref, [])) for parent in threads]


# --------------------------------------------------------------------------
# Presentation helpers (plain strings, no Qt) shared by the panel and the view
# --------------------------------------------------------------------------

# Traditional-Chinese names for the annotation kinds this reader reports.
KIND_LABELS = {
    "Text": "便利貼",
    "Highlight": "螢光標記",
    "FreeText": "文字方塊",
    "Underline": "底線",
    "StrikeOut": "刪除線",
    "Squiggly": "波浪底線",
    "Square": "方框",
    "Circle": "橢圓",
    "Line": "直線",
    "Polygon": "多邊形",
    "PolyLine": "折線",
    "Ink": "手繪",
}


def kind_label(entry) -> str:
    """Display name for an annotation's type.

    Acrobat shows its own localized type name ("螢光標示") in the comment list
    whenever an annotation carries no text of its own, and stores that name in
    ``/Subj``; prefer it so the app matches what the author saw in Acrobat.
    """
    return entry.subject or KIND_LABELS.get(entry.kind, entry.kind)


def summary_text(entry) -> str:
    """One-line gist of an annotation: its note text, else what it marks."""
    text = entry.note_text or entry.marked_text or entry.content
    return " ".join(str(text or "").split())


def tooltip_text(entry, replies=()) -> str:
    """Multi-line hover text: author, time, marked passage, note, replies."""
    lines = [f"第 {entry.page + 1} 頁　{kind_label(entry)}"]
    if entry.author:
        lines.append(f"作者：{entry.author}")
    if entry.modified:
        lines.append(f"修改時間：{entry.modified}")
    if entry.marked_text:
        lines.append(f"標記文字：{entry.marked_text}")
    if entry.note_text:
        lines.append(entry.note_text)
    elif not entry.marked_text and entry.content:
        lines.append(entry.content)
    for reply in replies or ():
        who = reply.author or "回覆"
        lines.append(f"↳ {who}：{summary_text(reply) or '（無文字內容）'}")
    return "\n".join(lines)
