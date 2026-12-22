"""Wave 4.2C reading interactions: tables, sections, bionic type, minimap, shortcuts."""

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings

from app.accessibility import find_shortcut_conflicts
from app.md_converter import convert_text
from app.reading_enhance import (
    EnhancePrefs,
    ancestor_indexes,
    apply_bionic_text,
    bionic_lead_length,
    bionic_segments,
    boot_script,
    filter_table_rows,
    headings_to_expand,
    load_enhance_prefs,
    minimap_markers,
    minimap_scroll_ratio,
    next_sort_state,
    parse_sort_value,
    restore_bionic_text,
    save_enhance_prefs,
    section_end_index,
    should_skip_bionic_node,
    sort_table_rows,
    viewport_indicator,
)
from app.shortcuts import ALL_SHORTCUTS, WINDOW_SHORTCUTS, shortcut_by_id

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"


@pytest.fixture(scope="module")
def js(qapp):
    from PySide6.QtQml import QJSEngine

    engine = QJSEngine()
    source = (ASSETS / "reading_enhance_logic.js").read_text(encoding="utf-8")
    loaded = engine.evaluate(source, "reading_enhance_logic.js")
    assert not loaded.isError(), loaded.toString()
    return engine


def _eval(engine, script):
    result = engine.evaluate("JSON.stringify((" + script + "))")
    assert not result.isError(), result.toString()
    return json.loads(result.toString())


def test_table_sort_cycles_and_is_numeric_aware():
    assert next_sort_state(None) == "asc"
    assert next_sort_state("asc") == "desc"
    assert next_sort_state("desc") == "none"
    rows = [["b", "10"], ["a", "2"], ["c", "9"]]
    assert sort_table_rows(rows, 1, "asc") == [1, 2, 0]
    assert sort_table_rows(rows, 1, "desc") == [0, 2, 1]
    assert sort_table_rows(rows, 0, "none", original=[0, 1, 2]) == [0, 1, 2]
    assert parse_sort_value("1,200")[0] == 0
    assert parse_sort_value("apple")[0] == 1


def test_table_filter_matches_any_cell_without_mutating_source():
    rows = [["Alpha", "1"], ["Beta", "2"], ["Alpine", "3"]]
    assert filter_table_rows(rows, "alp") == [0, 2]
    assert filter_table_rows(rows, "") == [0, 1, 2]
    assert rows[0][0] == "Alpha"


def test_js_table_sort_and_filter_match_python(js):
    rows = [["b", "10"], ["a", "2"], ["c", "9"]]
    ordered = _eval(
        js, "MarkdownViewerEnhance.sortTableRows(%s, 1, 'asc')" % json.dumps(rows)
    )
    assert ordered == [1, 2, 0]
    assert _eval(js, "MarkdownViewerEnhance.filterTableRows(%s, 'a')" % json.dumps(rows)) == [1]
    assert _eval(js, "MarkdownViewerEnhance.nextSortState('desc')") == "none"


def test_section_collapse_covers_until_equal_or_higher_heading():
    levels = [1, 2, 3, 2, 1]
    assert section_end_index(levels, 0) == 4
    assert section_end_index(levels, 1) == 3
    assert section_end_index(levels, 2) == 3
    assert ancestor_indexes(levels, 2) == [1, 0]
    assert headings_to_expand(levels, [0, 1], 2) == [1, 0]


def test_js_section_expand_matches_python(js):
    levels = [1, 2, 3, 2, 1]
    assert _eval(js, "MarkdownViewerEnhance.sectionEndIndex(%s, 1)" % json.dumps(levels)) == 3
    assert _eval(
        js, "MarkdownViewerEnhance.headingsToExpand(%s, [0,1], 2)" % json.dumps(levels)
    ) == [1, 0]


def test_bionic_emphasizes_latin_leads_and_restores_original_text():
    assert bionic_lead_length("I") == 1
    assert bionic_lead_length("Read") == 2
    segments = bionic_segments("Read 中文 notes")
    assert segments[0] == ("Re", True)
    html = apply_bionic_text("Read notes")
    assert 'class="bionic-lead"' in html
    assert restore_bionic_text(html) == "Read notes"
    assert should_skip_bionic_node("code")
    assert should_skip_bionic_node("pre")
    assert should_skip_bionic_node("div", "md-preview-minimap")
    assert not should_skip_bionic_node("p")


def test_js_bionic_segments_match_python(js):
    parts = _eval(js, "MarkdownViewerEnhance.bionicSegments('Read 中文')")
    assert parts[0]["lead"] is True
    assert parts[0]["text"] == "Re"
    assert _eval(js, "MarkdownViewerEnhance.shouldSkipBionicNode('kbd','')") is True


def test_minimap_markers_and_viewport_stay_normalized():
    markers = minimap_markers([(1, "intro", 0.0), (2, "later", 1.4)], [0.5])
    assert markers[0]["ratio"] == 0.0
    assert markers[1]["ratio"] == 1.0
    assert markers[2]["kind"] == "highlight"
    view = viewport_indicator(250, 250, 1000)
    assert view == {"top": 0.25, "height": 0.25}
    assert minimap_scroll_ratio(50, 200) == 0.25
    assert minimap_scroll_ratio(10, 0) == 0.0


def test_js_minimap_helpers_match_python(js):
    view = _eval(js, "MarkdownViewerEnhance.viewportIndicator(250, 250, 1000)")
    assert view["top"] == 0.25
    assert _eval(js, "MarkdownViewerEnhance.minimapScrollRatio(50, 200)") == 0.25


def test_enhance_prefs_persist(tmp_path):
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    defaults = load_enhance_prefs(settings)
    assert defaults.bionic is False
    assert defaults.minimap is False
    save_enhance_prefs(EnhancePrefs(bionic=True, minimap=True), settings)
    loaded = load_enhance_prefs(settings)
    assert loaded.bionic is True
    assert loaded.minimap is True


def test_boot_script_keeps_overlays_fixed_and_hides_print_chrome():
    script = boot_script(EnhancePrefs())
    assert "position: fixed" in script or "position:fixed" in script
    assert "md-preview-minimap" in script
    assert "@media print" in script
    assert "MarkdownViewerEnhance" in script
    css = (ASSETS / "preview_minimap.css").read_text(encoding="utf-8")
    assert "position: fixed" in css
    tables = (ASSETS / "preview_tables.js").read_text(encoding="utf-8")
    assert "fullscreen" in tables
    collapse = (ASSETS / "section_collapse.js").read_text(encoding="utf-8")
    assert "__mdRevealHeading" in collapse


def test_static_export_html_does_not_include_preview_enhance_chrome():
    html, _headings = convert_text("# Title\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n")
    assert "md-preview-minimap" not in html
    assert "md-table-toolbar" not in html
    assert "__mdLinkPreviewInstalled" not in html
    source = (ROOT / "app" / "html_portable_export.py").read_text(encoding="utf-8")
    assert "reading_enhance" not in source
    assert "preview_minimap" not in source


def test_new_shortcuts_have_zero_same_scope_conflicts():
    assert find_shortcut_conflicts(WINDOW_SHORTCUTS) == []
    assert find_shortcut_conflicts(ALL_SHORTCUTS) == []
    assert shortcut_by_id("view.bionic_reading").sequences == ("Ctrl+Alt+B",)
    assert shortcut_by_id("view.preview_minimap").sequences == ("Ctrl+Alt+M",)
    assert shortcut_by_id("view.expand_sections").sequences == ("Ctrl+Alt+E",)
    assert shortcut_by_id("view.collapse_sections").sequences == ("Ctrl+Alt+Shift+E",)
    window_sequences = [seq for spec in WINDOW_SHORTCUTS for seq in spec.sequences]
    assert len(window_sequences) == len(set(window_sequences))


def test_preview_assets_do_not_use_network_or_eval():
    forbidden = ("fetch(", "XMLHttpRequest", "WebSocket", "eval(", "new Function")
    for name in (
        "link_preview.js",
        "preview_tables.js",
        "section_collapse.js",
        "bionic_reading.js",
        "preview_minimap.js",
        "reading_enhance_logic.js",
    ):
        source = (ASSETS / name).read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in source
