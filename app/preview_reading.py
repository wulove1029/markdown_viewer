"""Persisted preview reading preferences (code tools and the reading ruler).

Page script keeps the fast path in the document. Qt settings are the copy that
survives a switch to another file, because ``file:`` pages do not share
``localStorage``. The bootstrap script only ever embeds booleans produced here.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator

from PySide6.QtCore import QSettings

from .settings_store import settings as default_settings

LINE_NUMBERS_KEY = "preview_code_line_numbers"
WORD_WRAP_KEY = "preview_code_word_wrap"
COLLAPSE_LONG_KEY = "preview_code_collapse_long"
RULER_KEY = "preview_reading_ruler"

_settings_override: QSettings | None = None


@dataclass(frozen=True)
class PreviewReadingPrefs:
    line_numbers: bool = False
    word_wrap: bool = False
    collapse_long: bool = True
    ruler: bool = False

    def to_host(self) -> dict[str, Any]:
        return {
            "code": {
                "lineNumbers": self.line_numbers,
                "wordWrap": self.word_wrap,
                "collapseLong": self.collapse_long,
            },
            "ruler": self.ruler,
        }


def _store(store: QSettings | None) -> QSettings:
    if store is not None:
        return store
    if _settings_override is not None:
        return _settings_override
    return default_settings()


@contextmanager
def override_preview_settings(store: QSettings) -> Iterator[None]:
    """Point preview preference reads and writes at *store* until the block ends."""
    global _settings_override
    previous = _settings_override
    _settings_override = store
    try:
        yield
    finally:
        _settings_override = previous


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


def load_preview_reading_prefs(store: QSettings | None = None) -> PreviewReadingPrefs:
    target = _store(store)
    defaults = PreviewReadingPrefs()
    return PreviewReadingPrefs(
        line_numbers=_as_bool(target.value(LINE_NUMBERS_KEY), defaults.line_numbers),
        word_wrap=_as_bool(target.value(WORD_WRAP_KEY), defaults.word_wrap),
        collapse_long=_as_bool(target.value(COLLAPSE_LONG_KEY), defaults.collapse_long),
        ruler=_as_bool(target.value(RULER_KEY), defaults.ruler),
    )


def save_preview_reading_prefs(
    prefs: PreviewReadingPrefs, store: QSettings | None = None
) -> None:
    target = _store(store)
    target.setValue(LINE_NUMBERS_KEY, prefs.line_numbers)
    target.setValue(WORD_WRAP_KEY, prefs.word_wrap)
    target.setValue(COLLAPSE_LONG_KEY, prefs.collapse_long)
    target.setValue(RULER_KEY, prefs.ruler)
    target.sync()


def merge_preview_reading_prefs(
    current: PreviewReadingPrefs, payload: str | dict[str, Any]
) -> PreviewReadingPrefs:
    if isinstance(payload, str):
        try:
            data: object = json.loads(payload)
        except json.JSONDecodeError:
            return current
    else:
        data = payload
    if not isinstance(data, dict):
        return current
    code = data.get("code")
    line_numbers = current.line_numbers
    word_wrap = current.word_wrap
    collapse_long = current.collapse_long
    ruler = current.ruler
    if isinstance(code, dict):
        if "lineNumbers" in code:
            line_numbers = _as_bool(code.get("lineNumbers"), line_numbers)
        if "wordWrap" in code:
            word_wrap = _as_bool(code.get("wordWrap"), word_wrap)
        if "collapseLong" in code:
            collapse_long = _as_bool(code.get("collapseLong"), collapse_long)
    if "ruler" in data:
        ruler = _as_bool(data.get("ruler"), ruler)
    return PreviewReadingPrefs(
        line_numbers=line_numbers,
        word_wrap=word_wrap,
        collapse_long=collapse_long,
        ruler=ruler,
    )


def save_preview_reading_patch(
    payload: str | dict[str, Any], store: QSettings | None = None
) -> PreviewReadingPrefs:
    updated = merge_preview_reading_prefs(load_preview_reading_prefs(store), payload)
    save_preview_reading_prefs(updated, store)
    return updated


def preview_prefs_bootstrap_js(payload: str) -> str:
    """Document-creation script. *payload* is re-serialized so it cannot break out."""
    prefs = merge_preview_reading_prefs(PreviewReadingPrefs(), payload)
    encoded = json.dumps(prefs.to_host(), ensure_ascii=False, separators=(",", ":"))
    return (
        "(function(){\n"
        f"  var prefs = {encoded};\n"
        "  window.__mdHostPrefs = prefs;\n"
        "  window.__mdBindPreviewPrefs = function (bridge) {\n"
        "    if (!bridge || window.__mdPreviewPrefsBound) return;\n"
        "    window.__mdPreviewPrefsBound = true;\n"
        "    window.__mdFlushPreviewPrefs = function () {\n"
        "      var pending = window.__mdPendingPreviewPrefs;\n"
        "      if (!pending || !bridge.setReadingPreviewPrefs) return;\n"
        "      try {\n"
        "        bridge.setReadingPreviewPrefs(JSON.stringify(pending));\n"
        "        window.__mdPendingPreviewPrefs = null;\n"
        "      } catch (error) {}\n"
        "    };\n"
        "    if (window.__mdPendingPreviewPrefs) window.__mdFlushPreviewPrefs();\n"
        "  };\n"
        "})();\n"
    )


def compose_interaction_js(logic: str, media: str) -> str:
    """Logic first, so the lightbox can call it in the same injection."""
    return logic.rstrip() + "\n" + media.lstrip()
