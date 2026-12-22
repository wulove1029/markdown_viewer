"""PDF fixtures built with pypdf and pypdfium2."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    BooleanObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    TextStringObject,
)

A4 = (595.0, 842.0)


def _font():
    return DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )


def _escape(text: str) -> str:
    return (
        str(text)
        .replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
    )


def write_pdf(
    path,
    *,
    pages: int = 1,
    width: float = A4[0],
    height: float = A4[1],
    texts: list[tuple[int, float, float, str, float]] | None = None,
    toc: list[tuple[int, str, int]] | None = None,
    password: str | None = None,
    owner_password: str | None = None,
    encrypt_algorithm: str = "AES-256",
    annots: list[dict] | None = None,
    drawings: list[tuple] | None = None,
    title: str | None = None,
    author: str | None = None,
) -> Path:
    """Write a simple PDF.

    ``texts`` items are ``(page, x, y_top, string, fontsize)`` in top-left points.
    ``toc`` items are ``(level, title, page1)``.
    """
    target = Path(path)
    writer = PdfWriter()
    font_ref = writer._add_object(_font())
    page_sizes = []
    for _ in range(max(1, pages)):
        page = writer.add_blank_page(width=width, height=height)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
        )
        page_sizes.append((width, height))

    commands: dict[int, list[bytes]] = {index: [] for index in range(len(writer.pages))}
    for page_index, x, y_top, text, fontsize in texts or []:
        _w, page_height = page_sizes[page_index]
        baseline = page_height - float(y_top)
        commands[page_index].append(
            f"BT /F1 {float(fontsize)} Tf {float(x)} {baseline} Td ({_escape(text)}) Tj ET".encode(
                "latin-1", "replace"
            )
        )
    for item in drawings or []:
        kind = item[0]
        page_index = item[1]
        _w, page_height = page_sizes[page_index]
        if kind == "rect":
            _k, page_index, x0, y0, x1, y1, color, fill = item
            pdf_y0 = page_height - float(y1)
            pdf_y1 = page_height - float(y0)
            r, g, b = color
            op = "f" if fill else "S"
            commands[page_index].append(
                f"{r} {g} {b} {'rg' if fill else 'RG'} {float(x0)} {pdf_y0} "
                f"{float(x1) - float(x0)} {pdf_y1 - pdf_y0} re {op}".encode("ascii")
            )
        elif kind == "line":
            _k, page_index, x0, y0, x1, y1, color = item
            r, g, b = color
            commands[page_index].append(
                f"{r} {g} {b} RG {float(x0)} {page_height - float(y0)} m "
                f"{float(x1)} {page_height - float(y1)} l S".encode("ascii")
            )

    for index, page in enumerate(writer.pages):
        stream = DecodedStreamObject()
        stream.set_data(b"\n".join(commands[index]) or b" ")
        page[NameObject("/Contents")] = writer._add_object(stream)

    if toc:
        parents: dict[int, object] = {}
        for level, title, page1 in toc:
            parent = parents.get(level - 1)
            item = writer.add_outline_item(
                title=title, page_number=max(0, int(page1) - 1), parent=parent
            )
            parents[level] = item

    if annots:
        _attach_annots(writer, annots, page_sizes)

    if title or author:
        meta = {}
        if title:
            meta["/Title"] = title
        if author:
            meta["/Author"] = author
        writer.add_metadata(meta)

    if password is not None or owner_password is not None:
        writer.encrypt(
            user_password=password or "",
            owner_password=owner_password or password or "owner",
            algorithm=encrypt_algorithm,
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("wb") as handle:
        writer.write(handle)
    return target


def _pdf_rect(page_height: float, x0, y0, x1, y1):
    return ArrayObject(
        [
            FloatObject(float(x0)),
            FloatObject(page_height - float(y1)),
            FloatObject(float(x1)),
            FloatObject(page_height - float(y0)),
        ]
    )


def _attach_annots(writer: PdfWriter, annots: list[dict], page_sizes) -> None:
    built: list[tuple[int, DictionaryObject, dict]] = []
    for spec in annots:
        page_index = int(spec.get("page", 0))
        _w, page_height = page_sizes[page_index]
        subtype = spec["subtype"]
        rect = spec.get("rect", (50, 50, 70, 70))
        annot = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject(f"/{subtype}"),
                NameObject("/Rect"): _pdf_rect(page_height, *rect),
            }
        )
        if spec.get("contents") is not None:
            annot[NameObject("/Contents")] = TextStringObject(str(spec["contents"]))
        if spec.get("author"):
            annot[NameObject("/T")] = TextStringObject(str(spec["author"]))
        if spec.get("subject"):
            annot[NameObject("/Subj")] = TextStringObject(str(spec["subject"]))
        if spec.get("color"):
            annot[NameObject("/C")] = ArrayObject(
                [FloatObject(float(c)) for c in spec["color"][:3]]
            )
        if spec.get("opacity") is not None:
            annot[NameObject("/CA")] = FloatObject(float(spec["opacity"]))
        if spec.get("name"):
            annot[NameObject("/Name")] = NameObject(f"/{spec['name']}")
        if spec.get("quad"):
            x0, y0, x1, y1 = spec["quad"]
            annot[NameObject("/QuadPoints")] = ArrayObject(
                [
                    FloatObject(float(x0)),
                    FloatObject(page_height - float(y0)),
                    FloatObject(float(x1)),
                    FloatObject(page_height - float(y0)),
                    FloatObject(float(x0)),
                    FloatObject(page_height - float(y1)),
                    FloatObject(float(x1)),
                    FloatObject(page_height - float(y1)),
                ]
            )
        if spec.get("line"):
            x0, y0, x1, y1 = spec["line"]
            annot[NameObject("/L")] = ArrayObject(
                [
                    FloatObject(float(x0)),
                    FloatObject(page_height - float(y0)),
                    FloatObject(float(x1)),
                    FloatObject(page_height - float(y1)),
                ]
            )
        if spec.get("vertices"):
            values = []
            for x, y in spec["vertices"]:
                values.extend(
                    [FloatObject(float(x)), FloatObject(page_height - float(y))]
                )
            annot[NameObject("/Vertices")] = ArrayObject(values)
        if spec.get("ink"):
            strokes = ArrayObject()
            for stroke in spec["ink"]:
                values = []
                for x, y in stroke:
                    values.extend(
                        [FloatObject(float(x)), FloatObject(page_height - float(y))]
                    )
                strokes.append(ArrayObject(values))
            annot[NameObject("/InkList")] = strokes
        if spec.get("rc"):
            annot[NameObject("/RC")] = TextStringObject(str(spec["rc"]))
        built.append((page_index, annot, spec))

    refs = []
    for page_index, annot, spec in built:
        refs.append(writer._add_object(annot))

    for index, (page_index, annot, spec) in enumerate(built):
        if spec.get("irt") is not None:
            annot[NameObject("/IRT")] = refs[int(spec["irt"])]
        if spec.get("popup_rect") is not None:
            _w, page_height = page_sizes[page_index]
            popup = DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Annot"),
                    NameObject("/Subtype"): NameObject("/Popup"),
                    NameObject("/Parent"): refs[index],
                    NameObject("/Rect"): _pdf_rect(page_height, *spec["popup_rect"]),
                    NameObject("/Open"): BooleanObject(bool(spec.get("popup_open"))),
                }
            )
            if spec.get("popup_contents"):
                popup[NameObject("/Contents")] = TextStringObject(
                    str(spec["popup_contents"])
                )
            popup_ref = writer._add_object(popup)
            annot[NameObject("/Popup")] = popup_ref
            page = writer.pages[page_index]
            existing = page.get("/Annots")
            array = ArrayObject(list(existing) if existing else [])
            array.append(popup_ref)
            page[NameObject("/Annots")] = array
        if spec.get("irt_missing"):
            from pypdf.generic import IndirectObject, NullObject

            missing = int(spec["irt_missing"])
            writer._objects.append(NullObject())
            annot[NameObject("/IRT")] = IndirectObject(missing, 0, writer)

    for page_index, page in enumerate(writer.pages):
        existing = page.get("/Annots")
        array = ArrayObject(list(existing) if existing else [])
        for index, (annot_page, _annot, _spec) in enumerate(built):
            if annot_page == page_index:
                array.append(refs[index])
        if array:
            page[NameObject("/Annots")] = array


def write_blank_pages(path, pages: int = 1, width: float = A4[0], height: float = A4[1]) -> Path:
    return write_pdf(path, pages=pages, width=width, height=height)


def pdf_page_count(path) -> int:
    return len(PdfReader(str(path)).pages)


def pdf_text(path) -> str:
    reader = PdfReader(str(path))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def pdf_page_texts(path) -> list[str]:
    return [page.extract_text() or "" for page in PdfReader(str(path)).pages]


def pdf_has_images(path) -> bool:
    reader = PdfReader(str(path))
    for page in reader.pages:
        images = getattr(page, "images", None)
        if images:
            return True
        resources = page.get("/Resources") or {}
        xobjects = resources.get("/XObject") if hasattr(resources, "get") else None
        if xobjects:
            return True
    return False


def pdf_page_size(path, page: int = 0) -> tuple[float, float]:
    box = PdfReader(str(path)).pages[page].mediabox
    return float(box.width), float(box.height)


def write_png(path, width: int, height: int, color=(210, 210, 210), dpi: int | None = None) -> Path:
    from PIL import Image

    target = Path(path)
    image = Image.new("RGB", (width, height), color)
    if dpi:
        image.save(target, dpi=(dpi, dpi))
    else:
        image.save(target)
    return target


def _installed_font(candidates: tuple[str, ...]) -> str:
    from PySide6.QtGui import QFontDatabase

    for name in candidates:
        if QFontDatabase.hasFamily(name):
            return name
    return candidates[0]


def write_qt_text_pdf(path, lines, *, width=420, height=320, fontsize=18) -> Path:
    """Paint text with Qt so CJK glyphs are embedded."""
    from PySide6.QtCore import QMarginsF, QSizeF
    from PySide6.QtGui import QFont, QPageLayout, QPageSize, QPainter, QPdfWriter

    target = Path(path)
    writer = QPdfWriter(str(target))
    writer.setPageSize(QPageSize(QSizeF(width, height), QPageSize.Unit.Point))
    writer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Point)
    writer.setResolution(72)
    painter = QPainter(writer)
    latin = QFont(
        _installed_font(("Segoe UI", "Arial", "Liberation Sans", "DejaVu Sans"))
    )
    latin.setPixelSize(int(fontsize))
    cjk = QFont(
        _installed_font(
            (
                "Microsoft JhengHei",
                "Microsoft YaHei",
                "WenQuanYi Micro Hei",
                "Noto Sans CJK TC",
                "Noto Sans TC",
            )
        )
    )
    cjk.setPixelSize(int(fontsize))
    for x, y, text in lines:
        painter.setFont(cjk if any(ord(ch) > 127 for ch in str(text)) else latin)
        painter.drawText(int(x), int(y), str(text))
    painter.end()
    return target


def encrypt_bytes(data: bytes, *, user_pw: str = "", owner_pw: str = "owner") -> bytes:
    reader = PdfReader(BytesIO(data))
    writer = PdfWriter()
    writer.append(reader)
    writer.encrypt(user_password=user_pw, owner_password=owner_pw, algorithm="AES-128")
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()
