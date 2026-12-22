"""Preview breadcrumb and reading-focus injection.

The CSS and JS live in ``assets/`` and are injected by the renderer. They are
not part of ``reading_media.js``, the static export HTML, or session state.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

_ASSETS = Path(__file__).resolve().parent.parent / "assets"

Heading = tuple[int, str, str | int]


def heading_trail(headings: list[Heading], active_anchor: str | int | None) -> list[Heading]:
    """Ancestor chain ending at *active_anchor*, or an empty list.

    The preview script in ``assets/section_breadcrumb.js`` follows the same
    rule: walk backward and keep the nearest heading of each shallower level.
    """
    if active_anchor is None or active_anchor == "":
        return []
    index = next(
        (position for position, item in enumerate(headings) if item[2] == active_anchor),
        None,
    )
    if index is None:
        return []
    trail = [headings[index]]
    level = int(headings[index][0])
    for previous in range(index - 1, -1, -1):
        previous_level = int(headings[previous][0])
        if previous_level < level:
            trail.append(headings[previous])
            level = previous_level
    trail.reverse()
    return trail


@lru_cache(maxsize=1)
def _styles() -> str:
    return (
        (_ASSETS / "section_breadcrumb.css").read_text(encoding="utf-8")
        + "\n"
        + (_ASSETS / "reading_focus.css").read_text(encoding="utf-8")
    )


@lru_cache(maxsize=1)
def _scripts() -> str:
    return (
        (_ASSETS / "section_breadcrumb.js").read_text(encoding="utf-8")
        + "\n"
        + (_ASSETS / "reading_focus.js").read_text(encoding="utf-8")
    )


def apply_focus_script(enabled: bool) -> str:
    """Toggle the focus class. Safe to run before or after the boot script."""
    flag = "true" if enabled else "false"
    return (
        "(function(){"
        f"document.documentElement.classList.toggle('md-reading-focus',{flag});"
        f"if(window.__mdSetReadingFocus) window.__mdSetReadingFocus({flag});"
        "})();"
    )


def boot_script(focus_enabled: bool = False) -> str:
    """Install the breadcrumb and focus styles/scripts, then apply *focus_enabled*."""
    return (
        "(function(){"
        "var css=%s;"
        "if(document.head && !document.getElementById('md-reading-chrome-style')){"
        "var style=document.createElement('style');"
        "style.id='md-reading-chrome-style';"
        "style.textContent=css;"
        "document.head.appendChild(style);"
        "}"
        "%s\n%s"
        "})();"
        % (json.dumps(_styles()), _scripts(), apply_focus_script(focus_enabled))
    )
