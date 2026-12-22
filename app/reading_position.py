"""Persist Markdown reading positions the same way PDF pages are remembered."""

from __future__ import annotations

import json
import math
from collections import OrderedDict
from collections.abc import Mapping

from PySide6.QtCore import QSettings

from .settings_store import APP as SETTINGS_APP
from .settings_store import ORG as SETTINGS_ORG

MARKDOWN_READING_POSITIONS_KEY = "markdown_reading_positions"
MARKDOWN_READING_POSITIONS_LIMIT = 200
MARKDOWN_READING_PROGRESS_KEY = "markdown_reading_progress"
_MAX_SCROLL = 50_000_000
_MAX_PATH_LENGTH = 4096
_MAX_SIGNATURE_PARTS = 8

# (signature, scroll_y, anchor or None). Signature is compared to the
# renderer's document signature before an anchor is reused.
ReadingPosition = tuple[tuple, int, dict | None]


def resolve_restore(
    signature,
    scroll_y: int | None,
    remembered: ReadingPosition | None,
    armed: tuple | None = None,
) -> tuple[int | None, dict | None]:
    """Choose the scroll and anchor for a Markdown load.

    An explicit armed restore (a bookmark jump) wins when its scroll matches
    the requested one, but its anchor is applied only when the stored document
    signature still matches. Otherwise the in-memory/persisted place is reused:
    a missing scroll adopts that place, and a supplied scroll adopts the anchor
    only when it lands within two pixels of the remembered scroll.
    """
    chosen = _optional_scroll(scroll_y)
    pending: dict | None = None
    if armed is not None and len(armed) >= 2:
        armed_scroll = _optional_scroll(armed[0])
        armed_anchor = _copy_anchor(armed[1])
        armed_signature = armed[2] if len(armed) > 2 else None
        if armed_scroll is not None and (
            chosen is None or abs(chosen - armed_scroll) <= 2
        ):
            if chosen is None:
                chosen = armed_scroll
            signature_ok = armed_signature is None or armed_signature == signature
            if signature_ok:
                pending = armed_anchor
    remembered_ok = _position_matches(remembered, signature)
    if chosen is None and remembered_ok and remembered is not None:
        chosen = remembered[1]
        if pending is None:
            pending = _copy_anchor(remembered[2])
    elif (
        pending is None
        and remembered_ok
        and remembered is not None
        and chosen is not None
        and abs(remembered[1] - chosen) <= 2
    ):
        pending = _copy_anchor(remembered[2])
    return chosen, pending


def load_reading_positions(settings: QSettings | None = None) -> OrderedDict[str, ReadingPosition]:
    """Return remembered places, oldest first. Bad payloads become an empty map."""
    raw = _settings(settings).value(MARKDOWN_READING_POSITIONS_KEY)
    payload = _json_object(raw)
    if payload is None:
        return OrderedDict()
    loaded: OrderedDict[str, ReadingPosition] = OrderedDict()
    for key, value in payload.items():
        position = _position_from_json(key, value)
        if position is not None:
            loaded[key] = position
        if len(loaded) >= MARKDOWN_READING_POSITIONS_LIMIT:
            break
    return loaded


def load_reading_position(
    path: str, settings: QSettings | None = None
) -> ReadingPosition | None:
    if not isinstance(path, str) or not path:
        return None
    return load_reading_positions(settings).get(path)


def remember_reading_position(
    path: str,
    signature,
    scroll_y: int,
    anchor,
    settings: QSettings | None = None,
) -> None:
    """Insert or refresh one place and drop the oldest past the cap."""
    record = _position_from_parts(path, signature, scroll_y, anchor)
    if record is None or not isinstance(path, str):
        return
    positions = load_reading_positions(settings)
    positions.pop(path, None)
    positions[path] = record
    while len(positions) > MARKDOWN_READING_POSITIONS_LIMIT:
        positions.popitem(last=False)
    _write_positions(positions, settings)


def remember_reading_progress(
    path: str, ratio: float, settings: QSettings | None = None
) -> None:
    """Persist the last preview reading ratio (0–1) for *path*."""
    if not isinstance(path, str) or not path or len(path) > _MAX_PATH_LENGTH:
        return
    cleaned = _optional_ratio(ratio)
    if cleaned is None:
        return
    progress = load_reading_progress_map(settings)
    progress.pop(path, None)
    progress[path] = cleaned
    while len(progress) > MARKDOWN_READING_POSITIONS_LIMIT:
        progress.popitem(last=False)
    _write_progress(progress, settings)


def load_reading_progress(
    path: str, settings: QSettings | None = None
) -> float | None:
    if not isinstance(path, str) or not path:
        return None
    return load_reading_progress_map(settings).get(path)


def load_reading_progress_map(
    settings: QSettings | None = None,
) -> OrderedDict[str, float]:
    raw = _settings(settings).value(MARKDOWN_READING_PROGRESS_KEY)
    payload = _json_object(raw)
    loaded: OrderedDict[str, float] = OrderedDict()
    if payload is None:
        return loaded
    for key, value in payload.items():
        if not isinstance(key, str) or not key or len(key) > _MAX_PATH_LENGTH:
            continue
        ratio = _optional_ratio(value)
        if ratio is None:
            continue
        loaded[key] = ratio
        if len(loaded) >= MARKDOWN_READING_POSITIONS_LIMIT:
            break
    return loaded


def reading_progress_percent(
    path: str,
    *,
    live_ratio: float | None = None,
    settings: QSettings | None = None,
) -> int:
    """Return 0–100 using the live preview ratio, then stored progress.

    A remembered scroll without a stored ratio still counts as started (1%)
    so a document that was opened is not shown as unread.
    """
    live = _optional_ratio(live_ratio) if live_ratio is not None else None
    if live is not None:
        return int(round(live * 100))
    stored = load_reading_progress(path, settings)
    if stored is not None:
        return int(round(stored * 100))
    remembered = load_reading_position(path, settings)
    if remembered is not None and remembered[1] > 0:
        return 1
    return 0


def migrate_reading_progress(mapping, settings: QSettings | None = None) -> None:
    if not isinstance(mapping, Mapping) or not mapping:
        return
    progress = load_reading_progress_map(settings)
    changed = False
    for old_path, new_path in mapping.items():
        if not isinstance(old_path, str) or old_path not in progress:
            continue
        ratio = progress.pop(old_path)
        changed = True
        if not isinstance(new_path, str) or not new_path or len(new_path) > _MAX_PATH_LENGTH:
            continue
        progress.pop(new_path, None)
        progress[new_path] = ratio
    if changed:
        while len(progress) > MARKDOWN_READING_POSITIONS_LIMIT:
            progress.popitem(last=False)
        _write_progress(progress, settings)


def migrate_reading_positions(mapping, settings: QSettings | None = None) -> None:
    """Move remembered places when a durable rename commits."""
    migrate_reading_progress(mapping, settings)
    if not isinstance(mapping, Mapping) or not mapping:
        return
    positions = load_reading_positions(settings)
    changed = False
    for old_path, new_path in mapping.items():
        if not isinstance(old_path, str) or old_path not in positions:
            continue
        record = positions.pop(old_path)
        changed = True
        if not isinstance(new_path, str) or not new_path or len(new_path) > _MAX_PATH_LENGTH:
            continue
        positions.pop(new_path, None)
        positions[new_path] = record
    if changed:
        while len(positions) > MARKDOWN_READING_POSITIONS_LIMIT:
            positions.popitem(last=False)
        _write_positions(positions, settings)


def bind_renderer(renderer) -> None:
    """Point a renderer at the shared QSettings map."""
    renderer._load_reading_position = load_reading_position
    renderer._persist_reading_position = remember_reading_position


def _settings(settings: QSettings | None) -> QSettings:
    if settings is not None:
        return settings
    return QSettings(SETTINGS_ORG, SETTINGS_APP)


def _write_progress(
    progress: OrderedDict[str, float], settings: QSettings | None
) -> None:
    payload = {path: ratio for path, ratio in progress.items()}
    _settings(settings).setValue(
        MARKDOWN_READING_PROGRESS_KEY,
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
    )


def _optional_ratio(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return None
    if isinstance(value, int):
        ratio = float(value)
    elif isinstance(value, float) and math.isfinite(value):
        ratio = value
    else:
        return None
    if ratio < 0.0 or ratio > 1.0:
        return None
    return ratio


def _write_positions(
    positions: OrderedDict[str, ReadingPosition], settings: QSettings | None
) -> None:
    payload = {path: _position_to_json(record) for path, record in positions.items()}
    _settings(settings).setValue(
        MARKDOWN_READING_POSITIONS_KEY,
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
    )


def _json_object(raw) -> dict | None:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    if isinstance(raw, str):
        if not raw.strip():
            return None
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return None
    if not isinstance(raw, dict):
        return None
    return raw


def _position_to_json(record: ReadingPosition) -> dict:
    signature, scroll_y, anchor = record
    return {
        "signature": list(signature),
        "scroll": scroll_y,
        "anchor": anchor,
    }


def _position_from_json(path, value) -> ReadingPosition | None:
    if not isinstance(path, str) or not path or len(path) > _MAX_PATH_LENGTH:
        return None
    if not isinstance(value, dict):
        return None
    return _position_from_parts(
        path, value.get("signature"), value.get("scroll"), value.get("anchor")
    )


def _position_from_parts(path, signature, scroll_y, anchor) -> ReadingPosition | None:
    if not isinstance(path, str) or not path or len(path) > _MAX_PATH_LENGTH:
        return None
    parsed_signature = _signature_from_json(signature)
    parsed_scroll = _optional_scroll(scroll_y)
    if parsed_signature is None or parsed_scroll is None:
        return None
    if anchor is None:
        parsed_anchor = None
    else:
        parsed_anchor = _copy_anchor(anchor)
        if parsed_anchor is None:
            return None
    return parsed_signature, parsed_scroll, parsed_anchor


def _signature_from_json(value) -> tuple | None:
    if isinstance(value, tuple):
        parts = list(value)
    elif isinstance(value, list):
        parts = value
    else:
        return None
    if not parts or len(parts) > _MAX_SIGNATURE_PARTS:
        return None
    cleaned = []
    for part in parts:
        if isinstance(part, bool) or not isinstance(part, (str, int, float)):
            return None
        if isinstance(part, float) and not math.isfinite(part):
            return None
        if isinstance(part, str) and len(part) > _MAX_PATH_LENGTH:
            return None
        cleaned.append(part)
    return tuple(cleaned)


def _optional_scroll(value) -> int | None:
    if isinstance(value, bool) or isinstance(value, str) or value is None:
        return None
    if isinstance(value, int):
        scroll = value
    elif isinstance(value, float) and math.isfinite(value) and value.is_integer():
        scroll = int(value)
    else:
        return None
    if scroll < 0 or scroll > _MAX_SCROLL:
        return None
    return scroll


def _copy_anchor(anchor) -> dict | None:
    if not isinstance(anchor, dict):
        return None
    line = anchor.get("line")
    offset = anchor.get("offset")
    if isinstance(line, bool) or not isinstance(line, int):
        return None
    if isinstance(offset, bool) or not isinstance(offset, (int, float)):
        return None
    if isinstance(offset, float) and not math.isfinite(offset):
        return None
    return {"line": line, "offset": float(offset)}


def _position_matches(remembered, signature) -> bool:
    return (
        isinstance(remembered, tuple)
        and len(remembered) >= 3
        and remembered[0] == signature
    )
