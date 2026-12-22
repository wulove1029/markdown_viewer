"""Reading interactions: tables, collapsible sections, bionic type, minimap.

Python owns preferences, testable algorithms, and the boot script that injects
the preview assets. Document chrome stays ``position: fixed`` so scroll restore
is not shifted. Print and static export never receive these controls.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Sequence

from PySide6.QtCore import QSettings

from .link_preview import load_hover_mode
from .settings_store import settings as default_settings

_ASSETS = Path(__file__).resolve().parent.parent / "assets"

BIONIC_KEY = "preview_bionic_reading"
MINIMAP_KEY = "preview_minimap"

_LATIN_WORD = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?")
_SKIP_BIONIC_TAGS = frozenset({
    "code", "pre", "kbd", "samp", "script", "style", "svg", "math",
    "textarea", "noscript",
})
_SKIP_BIONIC_CLASSES = frozenset({
    "md-link-preview", "md-preview-minimap", "md-table-toolbar",
    "md-table-fullscreen", "md-section-toggle", "md-section-breadcrumb",
    "reading-ruler", "md-footnote-preview", "katex", "math",
})


@dataclass(frozen=True)
class EnhancePrefs:
    hover_mode: str = "ctrl"
    bionic: bool = False
    minimap: bool = False

    def to_host(self) -> dict[str, Any]:
        return {
            "hoverMode": self.hover_mode,
            "bionic": self.bionic,
            "minimap": self.minimap,
        }


def _as_bool(value: object, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off", ""}:
            return False
        return default
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return bool(value)
    return default


def load_enhance_prefs(store: QSettings | None = None) -> EnhancePrefs:
    target = store if store is not None else default_settings()
    defaults = EnhancePrefs()
    return EnhancePrefs(
        hover_mode=load_hover_mode(target),
        bionic=_as_bool(target.value(BIONIC_KEY), defaults.bionic),
        minimap=_as_bool(target.value(MINIMAP_KEY), defaults.minimap),
    )


def save_enhance_prefs(prefs: EnhancePrefs, store: QSettings | None = None) -> None:
    target = store if store is not None else default_settings()
    target.setValue(BIONIC_KEY, prefs.bionic)
    target.setValue(MINIMAP_KEY, prefs.minimap)
    target.sync()


def next_sort_state(current: str | None) -> str:
    """Cycle original → ascending → descending → original."""
    if current == "asc":
        return "desc"
    if current == "desc":
        return "none"
    return "asc"


def parse_sort_value(text: str) -> tuple[int, float | str]:
    """Numeric-aware key: numbers sort before plain strings."""
    raw = (text or "").strip().replace(",", "")
    if raw.endswith("%"):
        raw = raw[:-1].strip()
    try:
        number = float(raw)
    except ValueError:
        return (1, (text or "").strip().casefold())
    if not math.isfinite(number):
        return (1, (text or "").strip().casefold())
    return (0, number)


def sort_table_rows(
    rows: Sequence[Sequence[str]],
    column: int,
    direction: str,
    original: Sequence[int] | None = None,
) -> list[int]:
    """Return row indexes after sorting *column*. ``none`` restores original order."""
    count = len(rows)
    order = list(original) if original is not None else list(range(count))
    if direction not in {"asc", "desc"} or column < 0:
        return list(range(count)) if original is None else list(original)
    reverse = direction == "desc"

    def key(index: int):
        row = rows[index]
        cell = row[column] if column < len(row) else ""
        kind, value = parse_sort_value(str(cell))
        return (kind, value, index)

    return sorted(order, key=key, reverse=reverse)


def filter_table_rows(rows: Sequence[Sequence[str]], query: str) -> list[int]:
    needle = (query or "").strip().casefold()
    if not needle:
        return list(range(len(rows)))
    matched = []
    for index, row in enumerate(rows):
        haystack = " ".join(str(cell) for cell in row).casefold()
        if needle in haystack:
            matched.append(index)
    return matched


def heading_level(tag: str) -> int:
    text = (tag or "").strip().lower()
    if len(text) == 2 and text[0] == "h" and text[1].isdigit():
        level = int(text[1])
        if 1 <= level <= 6:
            return level
    return 0


def section_end_index(levels: Sequence[int], start: int) -> int:
    """Index of the next heading whose level is equal or higher, or len(levels)."""
    if start < 0 or start >= len(levels):
        return len(levels)
    level = levels[start]
    for index in range(start + 1, len(levels)):
        if levels[index] <= level:
            return index
    return len(levels)


def ancestor_indexes(levels: Sequence[int], target: int) -> list[int]:
    """Headings whose sections contain *target*, nearest first."""
    if target < 0 or target >= len(levels):
        return []
    found: list[int] = []
    level = levels[target]
    for index in range(target - 1, -1, -1):
        if levels[index] < level:
            found.append(index)
            level = levels[index]
    return found


def headings_to_expand(
    levels: Sequence[int],
    collapsed: Iterable[int],
    target: int,
) -> list[int]:
    """Collapsed ancestors (and the target itself) that must open to reveal *target*."""
    closed = set(collapsed)
    needed = []
    if target in closed:
        needed.append(target)
    for index in ancestor_indexes(levels, target):
        if index in closed:
            needed.append(index)
    return needed


def bionic_lead_length(word: str) -> int:
    size = len(word)
    if size <= 1:
        return size
    if size <= 3:
        return 1
    if size <= 7:
        return 2
    return max(3, size // 2)


def bionic_segments(text: str) -> list[tuple[str, bool]]:
    """Split *text* into (chunk, emphasized) pairs. Non-Latin stays unchanged."""
    if not text:
        return []
    parts: list[tuple[str, bool]] = []
    cursor = 0
    for match in _LATIN_WORD.finditer(text):
        if match.start() > cursor:
            parts.append((text[cursor:match.start()], False))
        word = match.group(0)
        lead = bionic_lead_length(word)
        parts.append((word[:lead], True))
        if lead < len(word):
            parts.append((word[lead:], False))
        cursor = match.end()
    if cursor < len(text):
        parts.append((text[cursor:], False))
    return parts


def apply_bionic_text(text: str) -> str:
    chunks = []
    for chunk, lead in bionic_segments(text):
        if lead:
            chunks.append(f'<b class="bionic-lead">{_escape(chunk)}</b>')
        else:
            chunks.append(_escape(chunk))
    return "".join(chunks)


def restore_bionic_text(html: str) -> str:
    """Strip bionic lead tags, leaving the original characters."""
    return re.sub(
        r'<b class="bionic-lead">(.*?)</b>',
        r"\1",
        html or "",
        flags=re.IGNORECASE | re.DOTALL,
    )


def should_skip_bionic_node(tag: str, class_name: str = "") -> bool:
    if (tag or "").lower() in _SKIP_BIONIC_TAGS:
        return True
    classes = {item for item in (class_name or "").split() if item}
    return bool(classes & _SKIP_BIONIC_CLASSES)


def minimap_markers(
    headings: Sequence[tuple[int, str, float]],
    highlights: Sequence[float] = (),
) -> list[dict[str, Any]]:
    """Normalize heading / highlight positions to 0–1 ratios."""
    markers: list[dict[str, Any]] = []
    for level, anchor, ratio in headings:
        markers.append({
            "kind": "heading",
            "level": int(level),
            "id": str(anchor),
            "ratio": _clamp_ratio(ratio),
        })
    for ratio in highlights:
        markers.append({
            "kind": "highlight",
            "ratio": _clamp_ratio(ratio),
        })
    return markers


def viewport_indicator(scroll_y: float, view_height: float, doc_height: float) -> dict[str, float]:
    height = max(float(doc_height), 1.0)
    top = _clamp_ratio(float(scroll_y) / height)
    span = _clamp_ratio(float(view_height) / height)
    if top + span > 1:
        span = max(0.0, 1.0 - top)
    return {"top": top, "height": span}


def minimap_scroll_ratio(click_y: float, bar_height: float) -> float:
    if bar_height <= 0:
        return 0.0
    return _clamp_ratio(float(click_y) / float(bar_height))


def _clamp_ratio(value: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(number):
        return 0.0
    return max(0.0, min(1.0, number))


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


@lru_cache(maxsize=1)
def _styles() -> str:
    names = (
        "link_preview.css",
        "preview_tables.css",
        "section_collapse.css",
        "bionic_reading.css",
        "preview_minimap.css",
    )
    return "\n".join((_ASSETS / name).read_text(encoding="utf-8") for name in names)


@lru_cache(maxsize=1)
def _scripts() -> str:
    names = (
        "reading_enhance_logic.js",
        "link_preview.js",
        "preview_tables.js",
        "section_collapse.js",
        "bionic_reading.js",
        "preview_minimap.js",
    )
    return "\n".join((_ASSETS / name).read_text(encoding="utf-8") for name in names)


def apply_prefs_script(prefs: EnhancePrefs | None = None) -> str:
    payload = (prefs or load_enhance_prefs()).to_host()
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return (
        "(function(){"
        f"window.__mdReadingEnhancePrefs={encoded};"
        "if(window.__mdApplyReadingEnhance)window.__mdApplyReadingEnhance(window.__mdReadingEnhancePrefs);"
        "})();"
    )


def boot_script(prefs: EnhancePrefs | None = None) -> str:
    """Install enhance CSS/JS, then apply persisted toggles."""
    current = prefs or load_enhance_prefs()
    return (
        "(function(){"
        "var css=%s;"
        "if(document.head && !document.getElementById('md-reading-enhance-style')){"
        "var style=document.createElement('style');"
        "style.id='md-reading-enhance-style';"
        "style.textContent=css;"
        "document.head.appendChild(style);"
        "}"
        "%s\n%s"
        "})();"
        % (json.dumps(_styles()), _scripts(), apply_prefs_script(current))
    )


def run_preview_command(command: str) -> str:
    allowed = {
        "expandAll": "window.__mdExpandAllSections && window.__mdExpandAllSections();",
        "collapseAll": "window.__mdCollapseAllSections && window.__mdCollapseAllSections();",
        "toggleBionic": "window.__mdToggleBionic && window.__mdToggleBionic();",
        "toggleMinimap": "window.__mdToggleMinimap && window.__mdToggleMinimap();",
    }
    body = allowed.get(command)
    if not body:
        return "(function(){})();"
    return "(function(){" + body + "})();"


def toggle_bionic(window, checked=None) -> bool:
    prefs = load_enhance_prefs()
    enabled = (not prefs.bionic) if not isinstance(checked, bool) else checked
    save_enhance_prefs(EnhancePrefs(prefs.hover_mode, enabled, prefs.minimap))
    _sync_action(window, "_bionic_reading_action", enabled)
    _push_prefs(window)
    _status(window, "已開啟仿生閱讀" if enabled else "已關閉仿生閱讀")
    return enabled


def toggle_minimap(window, checked=None) -> bool:
    prefs = load_enhance_prefs()
    enabled = (not prefs.minimap) if not isinstance(checked, bool) else checked
    save_enhance_prefs(EnhancePrefs(prefs.hover_mode, prefs.bionic, enabled))
    _sync_action(window, "_preview_minimap_action", enabled)
    _push_prefs(window)
    _status(window, "已開啟預覽縮圖導覽" if enabled else "已關閉預覽縮圖導覽")
    return enabled


def expand_all_sections(window) -> None:
    _run_on_renderer(window, "expandAll")
    _status(window, "已展開全部章節")


def collapse_all_sections(window) -> None:
    _run_on_renderer(window, "collapseAll")
    _status(window, "已摺疊全部章節")


def _push_prefs(window) -> None:
    renderer = getattr(window, "_renderer", None)
    runner = getattr(renderer, "apply_reading_enhance_prefs", None)
    if callable(runner):
        runner()
        return
    preview = getattr(window, "_edit_preview", None)
    runner = getattr(preview, "apply_reading_enhance_prefs", None)
    if callable(runner):
        runner()


def _run_on_renderer(window, command: str) -> None:
    renderer = getattr(window, "_renderer", None)
    runner = getattr(renderer, "run_reading_enhance_command", None)
    if callable(runner):
        runner(command)


def _sync_action(window, name: str, enabled: bool) -> None:
    action = getattr(window, name, None)
    if action is not None and action.isChecked() != enabled:
        action.blockSignals(True)
        action.setChecked(enabled)
        action.blockSignals(False)


def _status(window, message: str) -> None:
    status = getattr(window, "statusBar", None)
    if callable(status):
        bar = status()
        if bar is not None:
            bar.showMessage(message, 3000)
