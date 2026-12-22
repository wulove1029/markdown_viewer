"""Queued and finished documents, persisted beside other reading state."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QSettings

from .reading_position import reading_progress_percent
from .settings_store import APP as SETTINGS_APP
from .settings_store import ORG as SETTINGS_ORG
from .web_security import is_network_path_link

READING_LIST_KEY = "reading_list"
READING_LIST_LIMIT = 200
_MAX_PATH = 4096
_MAX_TITLE = 80
_STATUSES = {"queued", "read"}


@dataclass(frozen=True)
class ReadingListItem:
    path: str
    status: str
    title: str = ""

    def label(self, percent: int) -> str:
        state = "已讀" if self.status == "read" else "待讀"
        name = self.title or Path(self.path).name
        return f"{name} · {state} · {max(0, min(100, int(percent)))}%"


def is_unsafe_reading_list_path(path: str) -> bool:
    """True when *path* is a UNC share or a Win32 device path."""
    if not isinstance(path, str) or not path.strip():
        return True
    return is_network_path_link(path)


def default_list_title(path: str) -> str:
    try:
        stem = Path(path).stem or Path(path).name
    except (TypeError, ValueError):
        stem = ""
    return (stem or "文件")[:_MAX_TITLE]


class ReadingListStore:
    """Ordered reading list. The oldest entry is dropped past the cap."""

    def __init__(self, settings: QSettings | None = None, limit: int = READING_LIST_LIMIT):
        self._settings = settings
        self.limit = max(1, int(limit))
        self.items: list[ReadingListItem] = []
        self.load()

    def load(self) -> None:
        raw = _settings(self._settings).value(READING_LIST_KEY)
        payload = _json_list(raw)
        self.items = []
        if payload is None:
            return
        seen: set[str] = set()
        for value in payload:
            item = _item_from_json(value)
            if item is None:
                continue
            key = item.path.casefold()
            if key in seen:
                continue
            seen.add(key)
            self.items.append(item)
            if len(self.items) >= self.limit:
                break

    def add(self, path: str, *, title: str = "", status: str = "queued") -> ReadingListItem | None:
        item = _clean_item(ReadingListItem(path=path, status=status, title=title))
        if item is None:
            return None
        existing = self.get(item.path)
        if existing is not None:
            return existing
        self.items.append(item)
        while len(self.items) > self.limit:
            del self.items[0]
        self.save()
        return item

    def remove(self, path: str) -> bool:
        if is_unsafe_reading_list_path(path):
            return False
        kept = [item for item in self.items if item.path != path]
        if len(kept) == len(self.items):
            folded = path.casefold()
            kept = [item for item in self.items if item.path.casefold() != folded]
        if len(kept) == len(self.items):
            return False
        self.items = kept
        self.save()
        return True

    def set_status(self, path: str, status: str) -> ReadingListItem | None:
        if status not in _STATUSES or is_unsafe_reading_list_path(path):
            return None
        for index, item in enumerate(self.items):
            if item.path != path and item.path.casefold() != path.casefold():
                continue
            updated = ReadingListItem(path=item.path, status=status, title=item.title)
            self.items[index] = updated
            self.save()
            return updated
        return None

    def toggle_status(self, path: str) -> ReadingListItem | None:
        current = self.get(path)
        if current is None:
            return None
        nxt = "queued" if current.status == "read" else "read"
        return self.set_status(current.path, nxt)

    def get(self, path: str) -> ReadingListItem | None:
        if not isinstance(path, str) or not path:
            return None
        for item in self.items:
            if item.path == path or item.path.casefold() == path.casefold():
                return item
        return None

    def save(self) -> None:
        payload = [_item_to_json(item) for item in self.items]
        _settings(self._settings).setValue(
            READING_LIST_KEY,
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        )

    def progress_percent(
        self,
        path: str,
        *,
        live_ratio: float | None = None,
        settings: QSettings | None = None,
    ) -> int:
        return reading_progress_percent(
            path, live_ratio=live_ratio, settings=settings or self._settings
        )


def migrate_reading_list(mapping, settings: QSettings | None = None) -> None:
    """Rewrite reading-list paths after a committed rename."""
    if not isinstance(mapping, Mapping) or not mapping:
        return
    store = ReadingListStore(settings)
    changed = False
    migrated: list[ReadingListItem] = []
    seen: set[str] = set()
    for item in store.items:
        target = mapping.get(item.path, item.path)
        if target != item.path:
            changed = True
        if (
            not isinstance(target, str)
            or is_unsafe_reading_list_path(target)
            or len(target) > _MAX_PATH
        ):
            changed = True
            continue
        key = target.casefold()
        if key in seen:
            changed = True
            continue
        seen.add(key)
        if target != item.path:
            item = ReadingListItem(path=target, status=item.status, title=item.title)
        migrated.append(item)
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


def _clean_title(title: str, path: str) -> str:
    cleaned = " ".join(str(title or "").split())
    if cleaned:
        return cleaned[:_MAX_TITLE]
    return default_list_title(path)


def _clean_item(item: ReadingListItem) -> ReadingListItem | None:
    if not isinstance(item, ReadingListItem):
        return None
    if (
        not isinstance(item.path, str)
        or is_unsafe_reading_list_path(item.path)
        or len(item.path) > _MAX_PATH
        or item.status not in _STATUSES
    ):
        return None
    return ReadingListItem(
        path=item.path,
        status=item.status,
        title=_clean_title(item.title, item.path),
    )


def _item_to_json(item: ReadingListItem) -> dict:
    return {"path": item.path, "status": item.status, "title": item.title}


def _item_from_json(value) -> ReadingListItem | None:
    if not isinstance(value, dict):
        return None
    path = value.get("path")
    status = value.get("status") or "queued"
    title = value.get("title") or ""
    if not isinstance(path, str) or not isinstance(status, str):
        return None
    if not isinstance(title, str):
        title = ""
    return _clean_item(ReadingListItem(path=path, status=status, title=title))
