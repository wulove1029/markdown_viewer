"""Breadcrumb and reading-focus injection stay out of exports and the network."""

import re
from pathlib import Path

from app.md_converter import convert_text
from app.reading_chrome import apply_focus_script, boot_script, heading_trail
from app.web_security import PREVIEW_CSP

_ROOT = Path(__file__).resolve().parents[1]
_ASSETS = (
    _ROOT / "assets" / "section_breadcrumb.css",
    _ROOT / "assets" / "section_breadcrumb.js",
    _ROOT / "assets" / "reading_focus.css",
    _ROOT / "assets" / "reading_focus.js",
)
_FORBIDDEN = re.compile(
    r"\bfetch\s*\(|XMLHttpRequest|\bWebSocket\b|\beval\s*\(|new\s+Function|"
    r"javascript:|http://|https://",
    re.IGNORECASE,
)


def test_heading_trail_keeps_ancestor_chain_only():
    headings = [
        (1, "指南", "guide"),
        (2, "安裝", "install"),
        (3, "Windows", "windows"),
        (1, "附錄", "appendix"),
        (2, "授權", "license"),
    ]
    assert [item[2] for item in heading_trail(headings, "windows")] == [
        "guide",
        "install",
        "windows",
    ]
    assert [item[2] for item in heading_trail(headings, "license")] == [
        "appendix",
        "license",
    ]
    assert heading_trail(headings, None) == []
    assert heading_trail(headings, "") == []
    assert heading_trail(headings, "missing") == []


def test_boot_script_is_print_safe_theme_aware_and_offline():
    script = boot_script(True)
    assert "md-section-breadcrumb" in script
    assert "md-reading-focus" in script
    assert "theme-dark" in script
    assert "theme-light" in script
    assert script.count("@media print") >= 2
    assert "display: none !important" in script
    assert "position: fixed" in script
    assert "position: sticky" not in script
    assert "opacity: 1 !important" in script
    assert _FORBIDDEN.search(script) is None
    assert "scrollIntoView" in script
    assert "<a " not in script
    assert "button" in script
    assert "__mdSetReadingFocus" in script
    assert "connect-src 'none'" in PREVIEW_CSP
    for path in _ASSETS:
        text = path.read_text(encoding="utf-8")
        assert _FORBIDDEN.search(text) is None
        if path.suffix == ".css":
            assert "@media print" in text

    focus_off = apply_focus_script(False)
    assert "md-reading-focus" in focus_off
    assert "false" in focus_off
    assert _FORBIDDEN.search(focus_off) is None


def test_static_export_and_reading_media_do_not_embed_the_chrome():
    html, _headings = convert_text("# 指南\n\n一段文字。\n", theme="dark")
    assert "md-section-breadcrumb" not in html
    assert "md-reading-focus" not in html
    assert 'class="theme-dark"' in html

    media = (_ROOT / "assets" / "reading_media.js").read_text(encoding="utf-8")
    session = (_ROOT / "app" / "session_state.py").read_text(encoding="utf-8")
    renderer = (_ROOT / "app" / "renderer.py").read_text(encoding="utf-8")
    assert "md-section-breadcrumb" not in media
    assert "md-reading-focus" not in media
    assert "reading_focus" not in session
    assert "md-section-breadcrumb" not in session
    assert "_reading_chrome_script" in renderer
    assert "reading_media.js" in renderer


def test_chrome_modules_do_not_touch_session_state():
    for name in ("reading_chrome.py", "reading_navigation.py", "heading_jump.py"):
        text = (_ROOT / "app" / name).read_text(encoding="utf-8")
        assert "session_state" not in text
        assert "QSettings" not in text
