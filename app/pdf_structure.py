"""pypdf-backed document adapter used by ToUnicode repair.

The repair code was written against a small xref API. This module maps that
API onto ``pypdf`` so stream bytes, trailer encryption flags, and page content
can be read and rewritten with pypdf.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DictionaryObject,
    IndirectObject,
    StreamObject,
)


def _pdf_syntax(obj: Any) -> str:
    """Serialize *obj* so indirect references appear as ``n g R``."""
    if obj is None:
        return "null"
    if isinstance(obj, IndirectObject):
        return f"{int(obj.idnum)} {int(obj.generation)} R"
    resolved = obj.get_object() if hasattr(obj, "get_object") else obj
    if isinstance(resolved, StreamObject) or isinstance(resolved, DictionaryObject):
        items = []
        for key, value in resolved.items():
            items.append(f"{key} {_pdf_syntax(value)}")
        body = "<< " + " ".join(items) + " >>"
        return body
    if isinstance(resolved, ArrayObject):
        return "[ " + " ".join(_pdf_syntax(item) for item in resolved) + " ]"
    return str(resolved)


def _kind_and_value(obj: Any) -> tuple[str, str]:
    if obj is None:
        return "null", "null"
    if isinstance(obj, IndirectObject):
        return "xref", f"{int(obj.idnum)} {int(obj.generation)} R"
    resolved = obj.get_object() if hasattr(obj, "get_object") else obj
    if resolved is None:
        return "null", "null"
    type_name = type(resolved).__name__
    text = str(resolved)
    if type_name == "NameObject" or text.startswith("/"):
        return "name", text if text.startswith("/") else f"/{text}"
    if isinstance(resolved, StreamObject):
        return "stream", ""
    if isinstance(resolved, DictionaryObject):
        return "dict", _pdf_syntax(resolved)
    if isinstance(resolved, ArrayObject):
        return "array", _pdf_syntax(resolved)
    if isinstance(resolved, bool):
        return "bool", "true" if resolved else "false"
    if isinstance(resolved, (int, float)):
        return "int", str(resolved)
    return "literal", text


class _PageAdapter:
    def __init__(self, doc: "PypdfDocument", page, index: int):
        self._doc = doc
        self._page = page
        self.number = index
        ref = getattr(page, "indirect_reference", None)
        self.xref = int(ref.idnum) if ref is not None else 0

    def get_contents(self) -> list[int]:
        raw = (
            self._page.raw_get("/Contents")
            if hasattr(self._page, "raw_get")
            else self._page.get("/Contents")
        )
        if raw is None:
            return []
        if isinstance(raw, IndirectObject):
            resolved = raw.get_object()
            if isinstance(resolved, ArrayObject):
                ids = []
                for item in resolved:
                    if isinstance(item, IndirectObject):
                        ids.append(int(item.idnum))
                    else:
                        ref = getattr(item, "indirect_reference", None)
                        if ref is not None:
                            ids.append(int(ref.idnum))
                return ids
            return [int(raw.idnum)]
        if isinstance(raw, ArrayObject):
            ids = []
            for item in raw:
                if isinstance(item, IndirectObject):
                    ids.append(int(item.idnum))
                else:
                    ref = getattr(item, "indirect_reference", None)
                    if ref is not None:
                        ids.append(int(ref.idnum))
            return ids
        ref = getattr(raw, "indirect_reference", None)
        return [int(ref.idnum)] if ref is not None else []


class PypdfDocument:
    """Minimal document facade matching the ToUnicode repair calls."""

    def __init__(self, data: bytes):
        self._data = data
        self.reader = PdfReader(BytesIO(data))
        self.is_pdf = True
        self.is_encrypted = bool(self.reader.is_encrypted)
        self.needs_pass = False
        if self.is_encrypted:
            # Owner-restricted files with an empty user password still open.
            self.needs_pass = not bool(self.reader.decrypt(""))
        self.writer: PdfWriter | None = None
        if not self.needs_pass:
            # Incremental writer keeps the reader's object ids. clone_from
            # renumbers objects, so a ToUnicode xref from the reader would
            # update the wrong writer stream and leave Chromium CMaps unchanged.
            self.writer = PdfWriter(BytesIO(data), incremental=True)
        self._updated_streams: dict[int, bytes] = {}

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def xref_length(self) -> int:
        ids = [0]
        for generation, table in (self.reader.xref or {}).items():
            if generation == 65535:
                continue
            ids.extend(int(key) for key in table)
        for generation, table in (self.reader.xref_objStm or {}).items():
            ids.extend(int(key) for key in table)
        return (max(ids) if ids else 0) + 1

    def _object(self, xref: int):
        if xref < 0:
            return self.reader.trailer
        try:
            return self.reader.get_object(int(xref))
        except Exception:
            return None

    def xref_get_key(self, xref: int, key: str) -> tuple[str, str]:
        target = self._object(-1 if xref < 0 else xref)
        if target is None:
            return "null", "null"
        if xref < 0:
            lookup = key if key.startswith("/") else f"/{key}"
            if lookup not in target:
                return "null", "null"
            return _kind_and_value(target[lookup])
        parts = [part for part in str(key).split("/") if part]
        current = target
        raw = None
        for index, part in enumerate(parts):
            if current is None:
                return "null", "null"
            resolved = current.get_object() if hasattr(current, "get_object") else current
            name = f"/{part}"
            if not hasattr(resolved, "__contains__") or name not in resolved:
                return "null", "null"
            raw = resolved.raw_get(name) if hasattr(resolved, "raw_get") else (
                resolved.get(name) if hasattr(resolved, "get") else resolved[name]
            )
            current = raw.get_object() if isinstance(raw, IndirectObject) else raw
        if raw is None:
            return "null", "null"
        if isinstance(raw, IndirectObject):
            return "xref", f"{int(raw.idnum)} {int(raw.generation)} R"
        return _kind_and_value(raw)

    def xref_stream(self, xref: int) -> bytes | None:
        if xref in self._updated_streams:
            return self._updated_streams[xref]
        obj = self._object(xref)
        if obj is None:
            return None
        resolved = obj.get_object() if hasattr(obj, "get_object") else obj
        if hasattr(resolved, "get_data"):
            try:
                return resolved.get_data()
            except Exception:
                return None
        return None

    def xref_object(self, xref: int, compressed: bool = True) -> str:
        obj = self._object(xref)
        if obj is None:
            return ""
        resolved = obj.get_object() if hasattr(obj, "get_object") else obj
        try:
            return _pdf_syntax(obj if compressed else resolved)
        except Exception:
            return str(resolved)

    def xref_is_stream(self, xref: int) -> bool:
        obj = self._object(xref)
        if obj is None:
            return False
        resolved = obj.get_object() if hasattr(obj, "get_object") else obj
        return isinstance(resolved, StreamObject) or hasattr(resolved, "get_data")

    def update_stream(self, xref: int, data: bytes) -> None:
        self._updated_streams[int(xref)] = bytes(data)
        if self.writer is None:
            return
        obj = self.writer.get_object(int(xref))
        if obj is None:
            return
        resolved = obj.get_object() if hasattr(obj, "get_object") else obj
        if hasattr(resolved, "set_data"):
            resolved.set_data(bytes(data))
        # Keep reader stream in sync for any later xref_stream() calls.
        reader_obj = self._object(int(xref))
        if reader_obj is not None and hasattr(reader_obj, "set_data"):
            try:
                reader_obj.set_data(bytes(data))
            except Exception:
                pass

    def __iter__(self):
        pages = self.reader.pages
        for index, page in enumerate(pages):
            yield _PageAdapter(self, page, index)

    def tobytes(self) -> bytes:
        if self.writer is None:
            return self._data
        buffer = BytesIO()
        self.writer.write(buffer)
        return buffer.getvalue()


def open_pdf_bytes(data: bytes) -> PypdfDocument:
    return PypdfDocument(data)
