"""Wave 4.1A preview reading features: sanitizer, lightbox, code tools, ruler, diagrams."""

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings

from app.md_converter import convert_text
from app.preview_reading import (
    COLLAPSE_LONG_KEY,
    LINE_NUMBERS_KEY,
    PreviewReadingPrefs,
    compose_interaction_js,
    load_preview_reading_prefs,
    merge_preview_reading_prefs,
    override_preview_settings,
    preview_prefs_bootstrap_js,
    save_preview_reading_patch,
    save_preview_reading_prefs,
)
from app.renderer import compose_interaction_js as renderer_compose

ROOT = Path(__file__).parents[1]
LOGIC = (ROOT / "assets" / "reading_logic.js").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def js(qapp):
    from PySide6.QtQml import QJSEngine

    engine = QJSEngine()
    loaded = engine.evaluate(LOGIC, "reading_logic.js")
    assert not loaded.isError(), loaded.toString()
    assert not engine.globalObject().property("MarkdownViewerReading").isUndefined()
    return engine


def _json(engine, script):
    result = engine.evaluate("JSON.stringify((" + script + "))")
    assert not result.isError(), result.toString() + "\n" + script
    return json.loads(result.toString())


def test_sanitize_strips_scripts_handlers_and_unsafe_urls(js):
    cases = {
        "<script>alert(1)</script><b>ok</b>": "<b>ok</b>",
        '<img src="x.png" onerror="alert(1)">': '<img src="x.png">',
        '<a href="javascript:alert(1)">x</a>': "<a>x</a>",
        '<a href="JaVaScRiPt:alert(1)">x</a>': "<a>x</a>",
        '<a href="java\nscript:alert(1)">x</a>': "<a>x</a>",
        '<a href="&#106;avascript:alert(1)">x</a>': "<a>x</a>",
        '<a href="&amp;#106;avascript:alert(1)">x</a>': "<a>x</a>",
        '<a href="data:text/html,<script>alert(1)</script>">x</a>': "<a>x</a>",
        '<a href="https://example.com/a">ok</a>': '<a href="https://example.com/a">ok</a>',
        '<a href="#fn1">1</a>': '<a href="#fn1">1</a>',
        '<a href="//evil.example/a">x</a>': "<a>x</a>",
        '<a href="file:///etc/passwd">x</a>': "<a>x</a>",
        '<img src="javascript:alert(1)">': "<img>",
        '<img src="data:image/png;base64,aaaa" alt="p">':
            '<img src="data:image/png;base64,aaaa" alt="p">',
        '<img src="data:image/svg+xml,<svg></svg>">': "<img>",
        "<svg><script>alert(1)</script><path d='M0 0'/></svg>": "",
        "<iframe src='https://evil.example'></iframe><p>keep</p>": "<p>keep</p>",
        '<div onclick="alert(1)" style="background:url(javascript:alert(1))">hi</div>':
            "<div>hi</div>",
        "<!-- <script>alert(1)</script> -->kept": "kept",
        '<p id="fn1" class="footnote-item">note</p>': "<p>note</p>",
        '<a href="vbscript:msgbox(1)">x</a>': "<a>x</a>",
        '<img/src="notes/a.png" onerror=alert(1)>': '<img src="notes/a.png">',
    }
    for raw, expected in cases.items():
        assert _json(js, "MarkdownViewerReading.sanitizeHtml(" + json.dumps(raw) + ")") == expected


def test_svg_sanitizer_keeps_graphics_and_drops_active_content(js):
    raw = (
        '<svg onload="alert(1)"><script>alert(1)</script>'
        '<path d="M0 0" onclick="alert(1)"></path>'
        '<style>path{fill:#fff}</style>'
        '<style>path{background:url(javascript:alert(1))}</style>'
        '<foreignObject><b>label</b><script>alert(1)</script></foreignObject></svg>'
    )
    cleaned = _json(js, "MarkdownViewerReading.sanitizeSvgMarkup(" + json.dumps(raw) + ")")
    assert "<script" not in cleaned.lower()
    assert "onload" not in cleaned.lower()
    assert "onclick" not in cleaned.lower()
    assert "javascript:" not in cleaned.lower()
    assert "<path" in cleaned
    assert 'd="M0 0"' in cleaned
    assert "<style>path{fill:#fff}</style>" in cleaned
    assert "<b>label</b>" in cleaned
    assert cleaned.startswith("<svg>")


def test_svg_use_allows_only_internal_fragment_refs(js):
    kept = _json(
        js,
        "MarkdownViewerReading.sanitizeSvgMarkup("
        + json.dumps('<svg><use href="#icon"/><use xlink:href="#mark"/></svg>')
        + ")",
    )
    assert 'href="#icon"' in kept
    assert 'href="#mark"' in kept
    assert "xlink:href" not in kept
    blocked = [
        '<svg><use href="https://evil.test/sprite.svg#icon"/></svg>',
        '<svg><use href="http://evil.test/sprite.svg#icon"/></svg>',
        '<svg><use href="file:///tmp/sprite.svg#icon"/></svg>',
        '<svg><use href="data:image/svg+xml,<svg></svg>"/></svg>',
        '<svg><use href="../sprite.svg#icon"/></svg>',
        '<svg><use href="sprite.svg#icon"/></svg>',
        '<svg><use xlink:href="https://evil.test/a.svg#x"/></svg>',
        '<svg><use href="#"/></svg>',
        '<svg><use href="javascript:alert(1)"/></svg>',
    ]
    for raw in blocked:
        cleaned = _json(
            js, "MarkdownViewerReading.sanitizeSvgMarkup(" + json.dumps(raw) + ")"
        )
        assert "href=" not in cleaned
        assert "xlink:href" not in cleaned
        assert "<use" in cleaned


def test_lightbox_zoom_pan_rotate_and_reset(js):
    identity = _json(js, "MarkdownViewerReading.createLightboxView()")
    assert identity == {"scale": 1, "x": 0, "y": 0, "rotation": 0}
    zoomed = _json(js, "MarkdownViewerReading.zoomByWheel({scale:1,x:0,y:0,rotation:0}, -100)")
    assert zoomed["scale"] == pytest.approx(1.12)
    assert zoomed["x"] == 0 and zoomed["rotation"] == 0
    out = _json(js, "MarkdownViewerReading.zoomByWheel({scale:1,x:0,y:0,rotation:0}, 100)")
    assert out["scale"] == pytest.approx(1 / 1.12)
    unchanged = _json(js, "MarkdownViewerReading.zoomByWheel({scale:1,x:2,y:3,rotation:90}, 0)")
    assert unchanged["scale"] == 1
    tiny = "{scale:0.3,x:0,y:0,rotation:0}"
    for _ in range(12):
        tiny = "MarkdownViewerReading.zoomByWheel(" + tiny + ", 400)"
    assert _json(js, tiny)["scale"] == pytest.approx(0.25)
    huge = "{scale:7,x:0,y:0,rotation:0}"
    for _ in range(8):
        huge = "MarkdownViewerReading.zoomByWheel(" + huge + ", -400)"
    assert _json(js, huge)["scale"] == pytest.approx(8)
    moved = _json(js, "MarkdownViewerReading.panBy({scale:2,x:1,y:2,rotation:0}, 10, -4)")
    assert moved == {"scale": 2, "x": 11, "y": -2, "rotation": 0}
    angle = "{scale:1,x:0,y:0,rotation:0}"
    for expected in (90, 180, 270, 0):
        angle = "MarkdownViewerReading.rotateQuarter(" + angle + ")"
        assert _json(js, angle)["rotation"] == expected
    assert _json(js, "MarkdownViewerReading.resetLightbox()") == identity
    transform = _json(
        js, "MarkdownViewerReading.lightboxTransform({scale:1.5,x:4,y:-2,rotation:90})"
    )
    assert transform == "translate(4px, -2px) rotate(90deg) scale(1.5)"


def test_code_prefs_persistence_collapse_and_clean_source(js):
    stored = _json(js, """
      (function () {
        var storage = MarkdownViewerReading.memoryStorage();
        var saved = MarkdownViewerReading.saveCodePrefs(storage, {
          lineNumbers: true, wordWrap: true, collapseLong: false, extra: "nope"
        });
        return {saved: saved, loaded: MarkdownViewerReading.loadCodePrefs(storage)};
      })()
    """)
    assert stored == {
        "saved": True,
        "loaded": {"lineNumbers": True, "wordWrap": True, "collapseLong": False},
    }
    hostile = _json(js, """
      (function () {
        var storage = {
          getItem: function () { throw new Error("denied"); },
          setItem: function () { throw new Error("denied"); }
        };
        return {
          loaded: MarkdownViewerReading.loadCodePrefs(storage),
          saved: MarkdownViewerReading.saveCodePrefs(storage, {
            lineNumbers: true, wordWrap: true, collapseLong: false
          }),
          broken: MarkdownViewerReading.loadCodePrefs(MarkdownViewerReading.memoryStorage({
            "markdown-viewer:code-block-prefs": "{not json"
          }))
        };
      })()
    """)
    assert hostile["loaded"] == {"lineNumbers": False, "wordWrap": False, "collapseLong": True}
    assert hostile["saved"] is False
    assert hostile["broken"]["collapseLong"] is True
    host = _json(js, """
      (function () {
        var storage = MarkdownViewerReading.memoryStorage();
        MarkdownViewerReading.saveCodePrefs(storage, {
          lineNumbers: true, wordWrap: true, collapseLong: false
        });
        return MarkdownViewerReading.resolveCodePrefs(storage, {
          code: {lineNumbers: false, wordWrap: false, collapseLong: true}
        });
      })()
    """)
    assert host == {"lineNumbers": False, "wordWrap": False, "collapseLong": True}
    threshold = _json(js, "MarkdownViewerReading.COLLAPSE_LINE_THRESHOLD")
    short = "\n".join("line" for _ in range(threshold))
    long = short + "\nmore"
    assert _json(js, "MarkdownViewerReading.shouldCollapse(" + json.dumps(short) +
                 ", {lineNumbers:false, wordWrap:false, collapseLong:true})") is False
    assert _json(js, "MarkdownViewerReading.shouldCollapse(" + json.dumps(long) +
                 ", {lineNumbers:false, wordWrap:false, collapseLong:true})") is True
    assert _json(js, "MarkdownViewerReading.shouldCollapse(" + json.dumps(long) +
                 ", {lineNumbers:false, wordWrap:false, collapseLong:false})") is False
    assert _json(js, 'MarkdownViewerReading.codeSourceFromPre("alpha\\nbeta\\n")') == "alpha\nbeta"
    assert "1 |" not in _json(js, 'MarkdownViewerReading.codeSourceFromPre("alpha\\n")')


def test_reading_ruler_tracks_steps_and_persists(js):
    band = _json(js, "MarkdownViewerReading.rulerGeometry(100, 28, 400)")
    assert band["height"] == 28
    assert band["top"] == pytest.approx(86)
    clamped = _json(js, "MarkdownViewerReading.rulerGeometry(-40, 28, 400)")
    assert clamped["top"] == 0
    low = _json(js, "MarkdownViewerReading.rulerGeometry(390, 28, 400)")
    assert low["top"] == pytest.approx(372)
    stepped = _json(js, "MarkdownViewerReading.stepRuler(86, 1, 28, 400, 28)")
    assert stepped["top"] == pytest.approx(114)
    up = _json(js, "MarkdownViewerReading.stepRuler(0, -1, 28, 400, 28)")
    assert up["top"] == 0
    saved = _json(js, """
      (function () {
        var storage = MarkdownViewerReading.memoryStorage();
        MarkdownViewerReading.saveRulerEnabled(storage, true);
        var fromDisk = MarkdownViewerReading.loadRulerEnabled(storage);
        var hostOff = MarkdownViewerReading.resolveRulerEnabled(storage, {ruler: false});
        MarkdownViewerReading.saveRulerEnabled(storage, false);
        return {fromDisk: fromDisk, hostOff: hostOff,
          after: MarkdownViewerReading.loadRulerEnabled(storage)};
      })()
    """)
    assert saved == {"fromDisk": True, "hostOff": False, "after": False}


def test_footnote_preview_position_stays_in_view(js):
    assert _json(js, 'MarkdownViewerReading.footnoteTargetId("#fn1")') == "fn1"
    assert _json(js, 'MarkdownViewerReading.footnoteTargetId("https://example.com#fn1")') == ""
    assert _json(js, "MarkdownViewerReading.shouldPreviewFootnote('#fn1', true, false)") is True
    assert _json(js, "MarkdownViewerReading.shouldPreviewFootnote('#fn1', true, true)") is False
    assert _json(js, "MarkdownViewerReading.shouldPreviewFootnote('#fn1', false, false)") is False
    assert _json(js, "MarkdownViewerReading.shouldPreviewFootnote('note', true, false)") is False
    below = _json(js, """MarkdownViewerReading.placeFloatingCard(
      {left: 20, top: 30, bottom: 48}, {width: 200, height: 80}, {width: 800, height: 600}, 8)""")
    assert below == {"left": 20, "top": 56}
    above = _json(js, """MarkdownViewerReading.placeFloatingCard(
      {left: 20, top: 520, bottom: 540},
      {width: 200, height: 120}, {width: 800, height: 600}, 8)""")
    assert above["top"] == 520 - 120 - 8
    clamped = _json(js, """MarkdownViewerReading.placeFloatingCard(
      {left: 700, top: 10, bottom: 24}, {width: 200, height: 80}, {width: 800, height: 600}, 8)""")
    assert clamped["left"] == 800 - 200 - 8
    assert clamped["left"] >= 8 and clamped["top"] >= 8


def test_diagram_zoom_eligibility(js):
    assert _json(js, "MarkdownViewerReading.diagramZoomEligible('ready', true)") is True
    assert _json(js, "MarkdownViewerReading.diagramZoomEligible('pending', true)") is False
    assert _json(js, "MarkdownViewerReading.diagramZoomEligible('error', true)") is False
    assert _json(js, "MarkdownViewerReading.diagramZoomEligible('ready', false)") is False
    assert _json(js, "MarkdownViewerReading.standaloneSvgEligible('0 0 200 80', '', '')") is True
    assert _json(js, "MarkdownViewerReading.standaloneSvgEligible('', '200', '80')") is False
    tiny_icon = _json(
        js, "MarkdownViewerReading.standaloneSvgEligible('0 0 10 10', '24', '24')"
    )
    assert tiny_icon is False


def test_qsettings_roundtrip_and_partial_patch(qapp, tmp_path):
    del qapp
    store = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    prefs = PreviewReadingPrefs(line_numbers=True, word_wrap=True, collapse_long=False, ruler=True)
    save_preview_reading_prefs(prefs, store)
    assert load_preview_reading_prefs(store) == prefs
    store.setValue(LINE_NUMBERS_KEY, "not-a-bool")
    store.setValue(COLLAPSE_LONG_KEY, "false")
    loaded = load_preview_reading_prefs(store)
    assert loaded.line_numbers is False
    assert loaded.collapse_long is False
    patched = save_preview_reading_patch(
        '{"code":{"wordWrap":false},"ruler":false,"ignored":1}', store
    )
    assert patched.word_wrap is False
    assert patched.ruler is False
    assert patched.collapse_long is False
    assert merge_preview_reading_prefs(prefs, "{") == prefs
    with override_preview_settings(store):
        from app.annotation_bridge import AnnotationBridge

        bridge = AnnotationBridge()
        seen = []
        bridge.previewPrefsChanged.connect(seen.append)
        bridge.setReadingPreviewPrefs('{"ruler":true}')
        assert load_preview_reading_prefs(store).ruler is True
        assert json.loads(seen[-1])["ruler"] is True


def test_bootstrap_script_is_boolean_data_only():
    script = preview_prefs_bootstrap_js(
        '{"code":{"lineNumbers":true,"wordWrap":false,"collapseLong":true},"ruler":false,'
        '"xss":"</script><script>alert(1)</script>"}'
    )
    assert "<script>" not in script
    assert "alert" not in script
    assert '"lineNumbers":true' in script
    assert "__mdBindPreviewPrefs" in script
    assert "__mdFlushPreviewPrefs" in script
    assert compose_interaction_js("LOGIC\n", "\nMEDIA") == "LOGIC\nMEDIA"
    assert renderer_compose is compose_interaction_js


def test_preview_html_wires_each_feature():
    plain, _ = convert_text("Just a paragraph.")
    assert "MarkdownViewerReading" in plain
    assert "mdReadingRuler" in plain
    assert "mdFootnotePreview" not in plain
    assert 'button("copy-btn"' not in plain
    assert "pointer-events: none" in plain

    notes, _ = convert_text("See the note[^n].\n\n[^n]: A <script>alert(1)</script> footnote.\n")
    assert 'class="footnotes"' in notes
    assert "mdFootnotePreview" in notes
    assert "sanitizeHtml" in notes
    assert "HOVER_HIDE_MS" in notes

    code, _ = convert_text("```python\nprint('copy me')\n```")
    assert 'button("copy-btn"' in code
    assert "行號" in code
    assert "換行" in code
    assert "md-code-fold" in code
    assert "insertBefore(gutter, pre)" in code
    assert "pre.innerText" in code
    assert "mdFootnotePreview" not in code

    graph, _ = convert_text("```mermaid\ngraph TD\nA-->B\n```", theme="dark")
    assert "diagram-zoom" in graph
    assert "openSvg" in graph
    assert "IntersectionObserver" in graph
    assert '"eager": false' in graph
    assert "mdDiagrams" in graph


def test_assets_keep_print_and_theme_rules_and_renderer_order():
    css = (ROOT / "assets" / "obsidian-light.css").read_text(encoding="utf-8")
    print_css = css[css.rfind("@media print"):]
    for selector in (".reading-ruler", ".reading-ruler-toggle", ".md-footnote-preview",
                     ".diagram-zoom", ".md-code-tools"):
        assert selector in print_css
    ruler_css = css[css.find(".reading-ruler"):css.find(".reading-ruler") + 280]
    assert "pointer-events: none" in ruler_css
    assert ".theme-dark .reading-ruler" in css
    assert ".theme-dark .md-footnote-preview" in css
    media = (ROOT / "assets" / "reading_media.js").read_text(encoding="utf-8")
    assert "zoomByWheel" in media and "panBy" in media
    assert "rotateQuarter" in media and "resetLightbox" in media
    assert "openSvg" in media and "sanitizeSvgMarkup" in media
    assert "Escape" in media and "showModal" in media
    renderer = (ROOT / "app" / "renderer.py").read_text(encoding="utf-8")
    injection = "compose_interaction_js(self._reading_logic_js, self._reading_media_js)"
    assert renderer.count(injection) == 2
    diagram = (ROOT / "assets" / "diagram_loading.js").read_text(encoding="utf-8")
    assert "ensureZoom" in diagram
    assert "IntersectionObserver" in diagram
    assert "@media print" in diagram and ".diagram-zoom" in diagram
