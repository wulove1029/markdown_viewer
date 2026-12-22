"""Persisted PDF reading preferences (night mode, ruler, layout, thumbnails)."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator

from PySide6.QtCore import QSettings

from .pdf_night import normalize_night_mode
from .pdf_page_transform import normalize_rotation
from .settings_store import settings as default_settings

NIGHT_KEY = "pdf_night_mode"
RULER_KEY = "pdf_reading_ruler"
THUMBS_KEY = "pdf_thumbnail_sidebar"
DUAL_KEY = "pdf_dual_page"
COVER_KEY = "pdf_cover_alone"
ROTATION_KEY = "pdf_page_rotation"
CROP_KEY = "pdf_crop_margins"
SMART_KEY = "pdf_smart_jump"

_settings_override: QSettings | None = None


@dataclass(frozen=True)
class PdfReadingPrefs:
    night_mode: str = "off"
    ruler: bool = False
    thumbnails: bool = False
    dual_page: bool = False
    cover_alone: bool = True
    rotation: int = 0
    crop_margins: bool = False
    smart_jump: bool = False


def _store(store: QSettings | None) -> QSettings:
    if store is not None:
        return store
    if _settings_override is not None:
        return _settings_override
    return default_settings()


@contextmanager
def override_pdf_reading_settings(store: QSettings) -> Iterator[None]:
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


def load_pdf_reading_prefs(store: QSettings | None = None) -> PdfReadingPrefs:
    target = _store(store)
    defaults = PdfReadingPrefs()
    return PdfReadingPrefs(
        night_mode=normalize_night_mode(target.value(NIGHT_KEY, defaults.night_mode)),
        ruler=_as_bool(target.value(RULER_KEY), defaults.ruler),
        thumbnails=_as_bool(target.value(THUMBS_KEY), defaults.thumbnails),
        dual_page=_as_bool(target.value(DUAL_KEY), defaults.dual_page),
        cover_alone=_as_bool(target.value(COVER_KEY), defaults.cover_alone),
        rotation=normalize_rotation(target.value(ROTATION_KEY, defaults.rotation)),
        crop_margins=_as_bool(target.value(CROP_KEY), defaults.crop_margins),
        smart_jump=_as_bool(target.value(SMART_KEY), defaults.smart_jump),
    )


def save_pdf_reading_prefs(
    prefs: PdfReadingPrefs, store: QSettings | None = None
) -> None:
    target = _store(store)
    target.setValue(NIGHT_KEY, normalize_night_mode(prefs.night_mode))
    target.setValue(RULER_KEY, bool(prefs.ruler))
    target.setValue(THUMBS_KEY, bool(prefs.thumbnails))
    target.setValue(DUAL_KEY, bool(prefs.dual_page))
    target.setValue(COVER_KEY, bool(prefs.cover_alone))
    target.setValue(ROTATION_KEY, normalize_rotation(prefs.rotation))
    target.setValue(CROP_KEY, bool(prefs.crop_margins))
    target.setValue(SMART_KEY, bool(prefs.smart_jump))
    target.sync()
