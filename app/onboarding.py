"""First-launch welcome sample selection and safe open helpers."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QSettings, QStandardPaths

from .i18n import get_language
from .settings_store import APP as _APP
from .settings_store import ORG as _ORG

WELCOME_SHOWN_KEY = "onboarding/welcome_shown"
SKIP_ENV = "MARKDOWN_VIEWER_SKIP_ONBOARDING"
WELCOME_EN = "welcome_en.md"
WELCOME_ZH_TW = "welcome_zh_tw.md"


def bundled_search_roots() -> list[Path]:
    roots: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass))
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent)
    roots.append(Path(__file__).resolve().parent.parent)
    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root)
        if key in seen:
            continue
        seen.add(key)
        unique.append(root)
    return unique


def welcome_filename(language: str | None = None) -> str:
    lang = language if language is not None else get_language()
    return WELCOME_ZH_TW if lang == "zh-TW" else WELCOME_EN


def find_welcome_asset(language: str | None = None) -> Path | None:
    name = welcome_filename(language)
    for root in bundled_search_roots():
        candidate = root / "assets" / name
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def default_welcome_copy_dir() -> Path:
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    if base:
        return Path(base) / "onboarding"
    return Path.home() / ".markdown-viewer" / "onboarding"


def _settings(settings: QSettings | None = None) -> QSettings:
    return settings if settings is not None else QSettings(_ORG, _APP)


def welcome_already_shown(settings: QSettings | None = None) -> bool:
    store = _settings(settings)
    value = store.value(WELCOME_SHOWN_KEY, False)
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def mark_welcome_shown(settings: QSettings | None = None) -> None:
    store = _settings(settings)
    store.setValue(WELCOME_SHOWN_KEY, True)
    store.sync()


def tests_or_headless_should_skip() -> bool:
    """Keep existing window/session tests on an empty startup tab."""
    if os.environ.get(SKIP_ENV, "").strip().lower() in {"1", "true", "yes", "on"}:
        return True
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    return False


def window_has_open_tabs(window: object) -> bool:
    tab_bar = getattr(window, "tab_bar", None) or getattr(window, "_tab_bar", None)
    if tab_bar is None:
        return False
    count = getattr(tab_bar, "count", None)
    if callable(count):
        try:
            return int(count()) > 0
        except Exception:
            return False
    return False


def should_show_welcome(
    window: object | None = None,
    *,
    cli_path: str = "",
    settings: QSettings | None = None,
    skip_test_env: bool = True,
) -> bool:
    """Return True only for a fresh, empty first launch."""
    if skip_test_env and tests_or_headless_should_skip():
        return False
    if welcome_already_shown(settings):
        return False
    if str(cli_path or "").strip():
        return False
    if window is not None and window_has_open_tabs(window):
        return False
    return True


def materialize_welcome_copy(
    source: Path,
    dest_dir: Path | None = None,
) -> Path:
    """Copy the bundled sample so edits never touch ``assets/``.

    An existing copy is returned untouched. A symlink at the destination raises
    ``OSError``; it is neither followed nor replaced.
    """
    target_dir = dest_dir if dest_dir is not None else default_welcome_copy_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / source.name
    if target.is_symlink():
        raise OSError(f"Refusing a symlink at the welcome copy path: {target}")
    if target.is_file():
        return target
    data = source.read_bytes()
    # Exclusive create: a file that appears after the check is not overwritten.
    with target.open("xb") as stream:
        stream.write(data)
    return target


def maybe_open_welcome(
    window: object,
    *,
    cli_path: str = "",
    settings: QSettings | None = None,
    dest_dir: Path | None = None,
    skip_test_env: bool = True,
    language: str | None = None,
) -> Path | None:
    """Open the matching welcome sample on first launch, then remember it."""
    if not should_show_welcome(
        window,
        cli_path=cli_path,
        settings=settings,
        skip_test_env=skip_test_env,
    ):
        return None
    source = find_welcome_asset(language)
    if source is None:
        return None
    try:
        opened = materialize_welcome_copy(source, dest_dir)
    except OSError:
        return None
    opener = getattr(window, "open_path", None)
    if callable(opener):
        opener(str(opened))
    mark_welcome_shown(settings)
    return opened
