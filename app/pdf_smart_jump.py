"""Sioyek-style PDF reference detection and target lookup.

Parsing and lookup are pure so tests do not need a document. PyMuPDF is loaded
only when a real file must be scanned, and a missing module returns no targets.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .pymupdf_loader import load_pymupdf

_FIGURE = re.compile(
    r"\b(?:figure|fig\.?)\s*(\d+(?:\.\d+)*)",
    re.IGNORECASE,
)
_TABLE = re.compile(
    r"\b(?:table|tab\.?)\s*(\d+(?:\.\d+)*)",
    re.IGNORECASE,
)
_SECTION = re.compile(
    r"(?:\b(?:section|sec\.?)\s*|§\s*)(\d+(?:\.\d+)*)",
    re.IGNORECASE,
)
_EQUATION = re.compile(
    r"\b(?:equation|eq\.?)\s*\(?\s*(\d+(?:\.\d+)*)\s*\)?",
    re.IGNORECASE,
)
_CITATION = re.compile(
    r"\[(\d{1,4})(?:\s*[,，]\s*\d{1,4})*(?:\s*[-–—]\s*\d{1,4})?\]"
)
_CN_FIGURE = re.compile(r"圖\s*(\d+(?:\.\d+)*)")
_CN_TABLE = re.compile(r"表\s*(\d+(?:\.\d+)*)")
_CN_EQUATION = re.compile(r"式\s*(\d+(?:\.\d+)*)")

_CAPTION_FIGURE = re.compile(
    r"^(?:figure|fig\.?)\s+(\d+(?:\.\d+)*)\b",
    re.IGNORECASE,
)
_CAPTION_TABLE = re.compile(
    r"^(?:table|tab\.?)\s+(\d+(?:\.\d+)*)\b",
    re.IGNORECASE,
)
_CAPTION_CN_FIGURE = re.compile(r"^圖\s*(\d+(?:\.\d+)*)")
_CAPTION_CN_TABLE = re.compile(r"^表\s*(\d+(?:\.\d+)*)")
_HEADING_SECTION = re.compile(
    r"^(?:section|sec\.?|§)\s*(\d+(?:\.\d+)*)\b",
    re.IGNORECASE,
)
_HEADING_NUMBER = re.compile(r"^(\d+(?:\.\d+)+)\s+\S")
_EQUATION_LINE = re.compile(
    r"^(?:equation|eq\.?)\s*\(?\s*(\d+(?:\.\d+)*)\s*\)?$|^\((\d+(?:\.\d+)*)\)$",
    re.IGNORECASE,
)
_BIB_BRACKET = re.compile(r"^\[(\d{1,4})\]")
_BIB_NUMBER = re.compile(r"^(\d{1,4})\.\s+\S")


@dataclass(frozen=True)
class TextWord:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass(frozen=True)
class ReferenceHit:
    kind: str
    label: str
    page: int
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class JumpTarget:
    kind: str
    label: str
    page: int
    x: float
    y: float
    height: float


def normalize_label(label: str) -> str:
    text = str(label).strip()
    if text.isdigit():
        return text.lstrip("0") or "0"
    return text


def group_lines(words: list[TextWord], *, y_tol: float = 2.5) -> list[list[TextWord]]:
    ordered = sorted(words, key=lambda word: (word.y0, word.x0))
    lines: list[list[TextWord]] = []
    current: list[TextWord] = []
    current_y: float | None = None
    for word in ordered:
        if current_y is None or abs(word.y0 - current_y) <= y_tol:
            current.append(word)
            if current_y is None:
                current_y = word.y0
        else:
            lines.append(sorted(current, key=lambda item: item.x0))
            current = [word]
            current_y = word.y0
    if current:
        lines.append(sorted(current, key=lambda item: item.x0))
    return lines


def _line_text(words: list[TextWord]) -> tuple[str, list[tuple[int, int, TextWord]]]:
    parts: list[str] = []
    spans: list[tuple[int, int, TextWord]] = []
    cursor = 0
    for index, word in enumerate(words):
        if index:
            parts.append(" ")
            cursor += 1
        start = cursor
        parts.append(word.text)
        cursor += len(word.text)
        spans.append((start, cursor, word))
    return "".join(parts), spans


def _bbox_for_span(
    spans: list[tuple[int, int, TextWord]], start: int, end: int
) -> tuple[float, float, float, float] | None:
    hit = [word for left, right, word in spans if right > start and left < end]
    if not hit:
        return None
    return (
        min(word.x0 for word in hit),
        min(word.y0 for word in hit),
        max(word.x1 for word in hit),
        max(word.y1 for word in hit),
    )


def _kind_for_match(match: re.Match[str]) -> tuple[str, str] | None:
    text = match.group(0)
    lowered = text.lower()
    if match.re is _CITATION:
        return ("citation", normalize_label(match.group(1)))
    if match.re in {_FIGURE, _CN_FIGURE} or lowered.startswith(("fig", "figure")):
        label = next((group for group in match.groups() if group), "")
        return ("figure", normalize_label(label))
    if match.re in {_TABLE, _CN_TABLE} or lowered.startswith(("tab", "table")):
        label = next((group for group in match.groups() if group), "")
        return ("table", normalize_label(label))
    if match.re in {_EQUATION, _CN_EQUATION} or lowered.startswith(("eq", "equation")):
        label = next((group for group in match.groups() if group), "")
        return ("equation", normalize_label(label))
    if match.re is _SECTION or text.startswith("§"):
        label = next((group for group in match.groups() if group), "")
        return ("section", normalize_label(label))
    return None


_REFERENCE_PATTERNS = (
    _FIGURE,
    _TABLE,
    _SECTION,
    _EQUATION,
    _CN_FIGURE,
    _CN_TABLE,
    _CN_EQUATION,
    _CITATION,
)


def parse_reference_words(words: list[TextWord], page: int = 0) -> list[ReferenceHit]:
    """Find in-text references on one page of words."""
    hits: list[ReferenceHit] = []
    for line in group_lines(words):
        text, spans = _line_text(line)
        occupied: list[tuple[int, int]] = []
        for pattern in _REFERENCE_PATTERNS:
            for match in pattern.finditer(text):
                if any(match.start() < right and match.end() > left for left, right in occupied):
                    continue
                classified = _kind_for_match(match)
                if classified is None or not classified[1]:
                    continue
                box = _bbox_for_span(spans, match.start(), match.end())
                if box is None:
                    continue
                kind, label = classified
                x0, y0, x1, y1 = box
                hits.append(
                    ReferenceHit(kind, label, page, x0, y0, max(1.0, x1 - x0), max(1.0, y1 - y0))
                )
                occupied.append((match.start(), match.end()))
    hits.sort(key=lambda hit: (hit.y, hit.x))
    return hits


def _target_from_line(kind: str, label: str, page: int, line: list[TextWord]) -> JumpTarget:
    return JumpTarget(
        kind,
        normalize_label(label),
        page,
        min(word.x0 for word in line),
        min(word.y0 for word in line),
        max(1.0, max(word.y1 for word in line) - min(word.y0 for word in line)),
    )


def targets_from_words(words: list[TextWord], page: int = 0) -> list[JumpTarget]:
    """Collect caption, heading, equation, and bibliography targets on one page."""
    found: list[JumpTarget] = []
    for line in group_lines(words):
        text, _spans = _line_text(line)
        stripped = text.strip()
        if not stripped:
            continue
        matchers = (
            ("figure", _CAPTION_FIGURE),
            ("table", _CAPTION_TABLE),
            ("figure", _CAPTION_CN_FIGURE),
            ("table", _CAPTION_CN_TABLE),
            ("section", _HEADING_SECTION),
            ("section", _HEADING_NUMBER),
            ("citation", _BIB_BRACKET),
        )
        matched = False
        for kind, pattern in matchers:
            match = pattern.match(stripped)
            if match:
                found.append(_target_from_line(kind, match.group(1), page, line))
                matched = True
                break
        if matched:
            continue
        equation = _EQUATION_LINE.match(stripped)
        if equation:
            label = equation.group(1) or equation.group(2)
            if label:
                found.append(_target_from_line("equation", label, page, line))
            continue
        bib = _BIB_NUMBER.match(stripped)
        if bib:
            found.append(_target_from_line("citation", bib.group(1), page, line))
    return found


def index_targets(pages: list[list[TextWord]]) -> dict[tuple[str, str], JumpTarget]:
    """First target wins, so the caption beats a later repeat of the same label."""
    index: dict[tuple[str, str], JumpTarget] = {}
    for page, words in enumerate(pages):
        for target in targets_from_words(words, page):
            index.setdefault((target.kind, target.label), target)
    return index


def resolve_reference(
    hit: ReferenceHit, index: dict[tuple[str, str], JumpTarget]
) -> JumpTarget | None:
    return index.get((hit.kind, hit.label))


def should_preview(hit: ReferenceHit, target: JumpTarget) -> bool:
    """Skip a preview when the hit is already the target caption."""
    if target.page != hit.page:
        return True
    return abs(target.y - hit.y) > 28.0


def reference_at(
    hits: list[ReferenceHit], x: float, y: float, *, pad: float = 2.0
) -> ReferenceHit | None:
    for hit in hits:
        if (
            hit.x - pad <= x <= hit.x + hit.width + pad
            and hit.y - pad <= y <= hit.y + hit.height + pad
        ):
            return hit
    return None


def words_from_fitz_page(page) -> list[TextWord]:
    words: list[TextWord] = []
    for item in page.get_text("words"):
        if len(item) < 5:
            continue
        text = str(item[4]).strip()
        if not text:
            continue
        words.append(
            TextWord(text, float(item[0]), float(item[1]), float(item[2]), float(item[3]))
        )
    return words


def scan_document_targets(
    path: str | Path, password: str = "", cancel=None
) -> dict[tuple[str, str], JumpTarget]:
    """Scan captions and headings. Returns {} when PyMuPDF cannot open the file.

    Pages are indexed one at a time so a long document does not keep every
    word box in memory. A set *cancel* event stops the scan between pages.
    """
    fitz = load_pymupdf()
    if fitz is None or not path:
        return {}
    index: dict[tuple[str, str], JumpTarget] = {}
    try:
        with fitz.open(str(path)) as document:
            if document.needs_pass and not document.authenticate(password or ""):
                return {}
            for page_index in range(document.page_count):
                if cancel is not None and cancel.is_set():
                    return {}
                for target in targets_from_words(
                    words_from_fitz_page(document[page_index]), page_index
                ):
                    index.setdefault((target.kind, target.label), target)
    except Exception:
        return {}
    return index


def page_words(path: str | Path, page: int, password: str = "") -> list[TextWord]:
    fitz = load_pymupdf()
    if fitz is None or not path or page < 0:
        return []
    try:
        with fitz.open(str(path)) as document:
            if document.needs_pass and not document.authenticate(password or ""):
                return []
            if page >= document.page_count:
                return []
            return words_from_fitz_page(document[page])
    except Exception:
        return []


def render_target_png(
    path: str | Path,
    page: int,
    y: float,
    *,
    band_height: float = 220.0,
    max_width: int = 420,
    password: str = "",
) -> bytes | None:
    """Render a horizontal band around *y*. None when PyMuPDF is unavailable."""
    fitz = load_pymupdf()
    if fitz is None or not path or page < 0:
        return None
    try:
        with fitz.open(str(path)) as document:
            if document.needs_pass and not document.authenticate(password or ""):
                return None
            if page >= document.page_count:
                return None
            pdf_page = document[page]
            rect = pdf_page.rect
            top = max(0.0, float(y) - 16.0)
            bottom = min(float(rect.height), top + max(48.0, float(band_height)))
            clip = fitz.Rect(0.0, top, float(rect.width), bottom)
            zoom = max_width / max(1.0, float(rect.width))
            pixmap = pdf_page.get_pixmap(
                matrix=fitz.Matrix(zoom, zoom),
                clip=clip,
                alpha=False,
            )
            return pixmap.tobytes("png")
    except Exception:
        return None


def place_preview(
    anchor_x: float,
    anchor_y: float,
    card_width: float,
    card_height: float,
    viewport_width: float,
    viewport_height: float,
    *,
    margin: float = 8.0,
) -> tuple[int, int]:
    left = anchor_x
    top = anchor_y + margin
    if top + card_height > viewport_height - margin:
        above = anchor_y - card_height - margin
        top = above if above >= margin else max(margin, viewport_height - card_height - margin)
    if left + card_width > viewport_width - margin:
        left = viewport_width - card_width - margin
    if left < margin:
        left = margin
    if top < margin:
        top = margin
    return (int(round(left)), int(round(top)))
