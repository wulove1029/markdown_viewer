"""Named reading marks stored in QSettings, in the style of Sioyek marks."""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QSettings

from .settings_store import APP as SETTINGS_APP
from .settings_store import ORG as SETTINGS_ORG
from .web_security import is_network_path_link

READING_BOOKMARKS_KEY = "reading_bookmarks"
READING_BOOKMARKS_LIMIT = 200
_MAX_NAME = 80
_MAX_PATH = 4096
_MAX_SCROLL = 50_000_000
_KINDS = {"markdown", "pdf", "text"}


@dataclass(frozen=True)
class Bookmark:
    """A named place in a file. PDF *page* and Markdown *scroll_y* are zero-based."""

    id: str
    path: str
    name: str
    kind: str
    scroll_y: int = 0
    page: int = 0
    anchor_line: int | None = None
    anchor_offset: float | None = None
    signature: tuple = ()
    heading: str = ""

    def fragment(self) -> str:
        if self.kind == "pdf":
            return f"page={self.page + 1}"
        return f"scroll={self.scroll_y}"

    def anchor(self) -> dict | None:
        if self.anchor_line is None or self.anchor_offset is None:
            return None
        return {"line": self.anchor_line, "offset": float(self.anchor_offset)}


def default_bookmark_name(heading: str, path: str) -> str:
    """Prefer the current heading, then the file stem."""
    title = " ".join(str(heading or "").split())
    if title:
        return title[:_MAX_NAME]
    try:
        stem = Path(path).stem or Path(path).name
    except (TypeError, ValueError):
        stem = ""
    return (stem or "書籤")[:_MAX_NAME]


def is_unsafe_bookmark_path(path: str) -> bool:
    """True when *path* is a UNC share or a Win32 device path.

    ``is_network_path_link`` folds backslashes to slashes, so ``\\\\host\\share``,
    ``//host/share``, ``\\\\?\\...`` and ``\\\\.\\...`` are all refused before
    any bookmark is stored or opened.
    """
    if not isinstance(path, str) or not path.strip():
        return True
    return is_network_path_link(path)


class BookmarkStore:
    """Ordered bookmark list. The oldest entry is dropped past the cap."""

    def __init__(self, settings: QSettings | None = None, limit: int = READING_BOOKMARKS_LIMIT):
        self._settings = settings
        self.limit = max(1, int(limit))
        self.items: list[Bookmark] = []
        self.load()

    def load(self) -> None:
        raw = _settings(self._settings).value(READING_BOOKMARKS_KEY)
        payload = _json_list(raw)
        self.items = []
        if payload is None:
            return
        for value in payload:
            mark = _bookmark_from_json(value)
            if mark is not None and all(existing.id != mark.id for existing in self.items):
                self.items.append(mark)
            if len(self.items) >= self.limit:
                break

    def add(self, mark: Bookmark) -> Bookmark | None:
        cleaned = _clean_bookmark(mark)
        if cleaned is None or any(existing.id == cleaned.id for existing in self.items):
            return None
        self.items.append(cleaned)
        while len(self.items) > self.limit:
            del self.items[0]
        self.save()
        return cleaned

    def rename(self, bookmark_id: str, name: str) -> Bookmark | None:
        cleaned_name = _clean_name(name)
        if cleaned_name is None:
            return None
        for index, mark in enumerate(self.items):
            if mark.id != bookmark_id:
                continue
            updated = Bookmark(
                id=mark.id,
                path=mark.path,
                name=cleaned_name,
                kind=mark.kind,
                scroll_y=mark.scroll_y,
                page=mark.page,
                anchor_line=mark.anchor_line,
                anchor_offset=mark.anchor_offset,
                signature=mark.signature,
                heading=mark.heading,
            )
            self.items[index] = updated
            self.save()
            return updated
        return None

    def delete(self, bookmark_id: str) -> bool:
        kept = [mark for mark in self.items if mark.id != bookmark_id]
        if len(kept) == len(self.items):
            return False
        self.items = kept
        self.save()
        return True

    def get(self, bookmark_id: str) -> Bookmark | None:
        for mark in self.items:
            if mark.id == bookmark_id:
                return mark
        return None

    def save(self) -> None:
        payload = [_bookmark_to_json(mark) for mark in self.items]
        _settings(self._settings).setValue(
            READING_BOOKMARKS_KEY,
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        )


def new_bookmark(
    *,
    path: str,
    kind: str,
    name: str,
    scroll_y: int = 0,
    page: int = 0,
    anchor: dict | None = None,
    signature: tuple | None = None,
    heading: str = "",
    bookmark_id: str | None = None,
) -> Bookmark | None:
    line = None
    offset = None
    if isinstance(anchor, dict):
        raw_line = anchor.get("line")
        raw_offset = anchor.get("offset")
        if (
            isinstance(raw_line, int)
            and not isinstance(raw_line, bool)
            and isinstance(raw_offset, (int, float))
            and not isinstance(raw_offset, bool)
            and math.isfinite(float(raw_offset))
        ):
            line = raw_line
            offset = float(raw_offset)
    return _clean_bookmark(
        Bookmark(
            id=bookmark_id or uuid.uuid4().hex,
            path=path,
            name=name,
            kind=kind,
            scroll_y=scroll_y,
            page=page,
            anchor_line=line,
            anchor_offset=offset,
            signature=tuple(signature or ()),
            heading=str(heading or ""),
        )
    )


def migrate_reading_bookmarks(mapping, settings: QSettings | None = None) -> None:
    """Rewrite bookmark paths after a committed rename."""
    if not isinstance(mapping, Mapping) or not mapping:
        return
    store = BookmarkStore(settings)
    changed = False
    migrated: list[Bookmark] = []
    for mark in store.items:
        target = mapping.get(mark.path, mark.path)
        if target != mark.path:
            changed = True
        if (
            not isinstance(target, str)
            or is_unsafe_bookmark_path(target)
            or len(target) > _MAX_PATH
        ):
            changed = True
            continue
        if target != mark.path:
            mark = Bookmark(
                id=mark.id,
                path=target,
                name=mark.name,
                kind=mark.kind,
                scroll_y=mark.scroll_y,
                page=mark.page,
                anchor_line=mark.anchor_line,
                anchor_offset=mark.anchor_offset,
                signature=mark.signature,
                heading=mark.heading,
            )
        migrated.append(mark)
    if changed:
        store.items = migrated
        store.save()


def _settings(settings: QSettings | None) -> QSettings:
    if settings is not None:
        return settings
    return QSettings(SETTINGS_ORG, SETTINGS_APP)


def _json_list(raw) -> list | None:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    if isinstance(raw, str):
        if not raw.strip():
            return None
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return None
    if not isinstance(raw, list):
        return None
    return raw


def _clean_name(name: str) -> str | None:
    if not isinstance(name, str):
        return None
    cleaned = " ".join(name.split())
    if not cleaned:
        return None
    return cleaned[:_MAX_NAME]


def _clean_count(value, upper: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 0 or value > upper:
        return None
    return value


def _clean_signature(signature) -> tuple | None:
    if signature is None:
        return ()
    if not isinstance(signature, tuple):
        return None
    if len(signature) > 8:
        return None
    for part in signature:
        if isinstance(part, bool) or not isinstance(part, (str, int, float)):
            return None
        if isinstance(part, float) and not math.isfinite(part):
            return None
    return signature


def _clean_bookmark(mark: Bookmark) -> Bookmark | None:
    if not isinstance(mark, Bookmark):
        return None
    name = _clean_name(mark.name)
    scroll_y = _clean_count(mark.scroll_y, _MAX_SCROLL)
    page = _clean_count(mark.page, _MAX_SCROLL)
    signature = _clean_signature(mark.signature)
    anchor_ok = (mark.anchor_line is None and mark.anchor_offset is None) or (
        isinstance(mark.anchor_line, int)
        and not isinstance(mark.anchor_line, bool)
        and isinstance(mark.anchor_offset, (int, float))
        and not isinstance(mark.anchor_offset, bool)
        and math.isfinite(float(mark.anchor_offset))
    )
    if (
        name is None
        or scroll_y is None
        or page is None
        or signature is None
        or not anchor_ok
        or not isinstance(mark.id, str)
        or not mark.id
        or len(mark.id) > 64
        or is_unsafe_bookmark_path(mark.path)
        or len(mark.path) > _MAX_PATH
        or mark.kind not in _KINDS
    ):
        return None
    offset = None if mark.anchor_offset is None else float(mark.anchor_offset)
    return Bookmark(
        id=mark.id,
        path=mark.path,
        name=name,
        kind=mark.kind,
        scroll_y=scroll_y,
        page=page,
        anchor_line=mark.anchor_line,
        anchor_offset=offset,
        signature=signature,
        heading=str(mark.heading or "")[:_MAX_NAME],
    )


def _bookmark_to_json(mark: Bookmark) -> dict:
    payload = {
        "id": mark.id,
        "path": mark.path,
        "name": mark.name,
        "kind": mark.kind,
        "scroll": mark.scroll_y,
        "page": mark.page,
        "heading": mark.heading,
        "signature": list(mark.signature),
    }
    if mark.anchor_line is not None and mark.anchor_offset is not None:
        payload["anchor"] = {"line": mark.anchor_line, "offset": mark.anchor_offset}
    return payload


def _bookmark_from_json(value) -> Bookmark | None:
    if not isinstance(value, dict):
        return None
    mark_id = value.get("id")
    path = value.get("path")
    name = value.get("name")
    kind = value.get("kind")
    if (
        not isinstance(mark_id, str)
        or not isinstance(path, str)
        or not isinstance(name, str)
        or not isinstance(kind, str)
    ):
        return None
    scroll = value.get("scroll", 0)
    page = value.get("page", 0)
    if isinstance(scroll, bool) or not isinstance(scroll, int):
        return None
    if isinstance(page, bool) or not isinstance(page, int):
        return None
    parsed_anchor = _anchor_parts(value.get("anchor"))
    if parsed_anchor is None:
        return None
    line, offset = parsed_anchor
    signature = value.get("signature") or ()
    if isinstance(signature, list):
        signature = tuple(signature)
    if not isinstance(signature, tuple):
        return None
    heading = value.get("heading") or ""
    if not isinstance(heading, str):
        heading = ""
    return _clean_bookmark(
        Bookmark(
            id=mark_id,
            path=path,
            name=name,
            kind=kind,
            scroll_y=scroll,
            page=page,
            anchor_line=line,
            anchor_offset=offset,
            signature=signature,
            heading=heading,
        )
    )


def _anchor_parts(anchor) -> tuple[int | None, float | None] | None:
    """Return a line/offset pair, ``(None, None)`` when absent, or None if invalid."""
    if anchor is None:
        return None, None
    if not isinstance(anchor, dict):
        return None
    raw_line = anchor.get("line")
    raw_offset = anchor.get("offset")
    if isinstance(raw_line, bool) or not isinstance(raw_line, int):
        return None
    if isinstance(raw_offset, bool) or not isinstance(raw_offset, (int, float)):
        return None
    offset = float(raw_offset)
    if not math.isfinite(offset):
        return None
    return raw_line, offset
