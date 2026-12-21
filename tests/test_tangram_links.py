"""Tangram bidirectional links, deep-link mode, and heading suggestions."""

from __future__ import annotations

from urllib.parse import quote

import pytest

from app.frontmatter_properties import PropertiesDocument
from app.tangram_links import (
    build_markdownviewer_open_url,
    build_tangram_article_url,
    is_safe_http_url,
    normalize_tangram_base_url,
    parse_tangram_article_url,
    read_tangram_properties,
    tangram_url_for_document,
    update_tangram_properties,
)
from app.url_protocol import parse_open_target, parse_open_url, suggest_heading

BASE = "https://tangram.tms-lab.online"
ARTICLE_ID = "0734d612-63e9-4270-9ef5-ca79b63cb244"


def test_build_tangram_url_from_id_and_base():
    url = build_tangram_article_url(tangram_id=ARTICLE_ID, base_url=BASE)
    assert url == f"{BASE}/{ARTICLE_ID}"


def test_build_tangram_url_prefers_explicit_tangram_url():
    explicit = "https://tangram.example/notes/custom"
    url = build_tangram_article_url(
        tangram_url=explicit,
        tangram_id=ARTICLE_ID,
        base_url=BASE,
        heading="Intro Section",
    )
    assert url == explicit + "#" + quote("Intro Section", safe="")


def test_build_tangram_url_requires_base_when_only_id_is_present():
    assert build_tangram_article_url(tangram_id=ARTICLE_ID, base_url="") is None
    assert build_tangram_article_url(tangram_id=ARTICLE_ID) is None


def test_normalize_base_url_empty_and_strips_slash():
    assert normalize_tangram_base_url("") == ""
    assert normalize_tangram_base_url("  ") == ""
    assert normalize_tangram_base_url(BASE + "/") == BASE


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1)",
        "file:///C:/docs/a.md",
        "file://server/share/a.md",
        "\\\\server\\share\\note",
        "//server/share/note",
        "data:text/html,hi",
        "vbscript:msgbox",
        "C:\\docs\\a.md",
        "",
        "https://",
        "http://",
    ],
)
def test_reject_unsafe_tangram_schemes(url):
    assert is_safe_http_url(url) is False
    assert parse_tangram_article_url(url) is None
    assert build_tangram_article_url(tangram_url=url) is None
    if url.strip():
        assert normalize_tangram_base_url(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://tangram.tms-lab.online/page",
        "http://localhost:8080/notes/1",
        "HTTPS://Tangram.Example/a",
    ],
)
def test_accept_http_https_tangram_urls(url):
    assert is_safe_http_url(url) is True
    parsed = parse_tangram_article_url(url)
    assert parsed is not None
    assert parsed["url"].lower().startswith(("http://", "https://"))


def test_parse_tangram_article_url_extracts_id_and_heading():
    raw = f"{BASE}/{ARTICLE_ID}#{quote('中文 標題', safe='')}"
    parsed = parse_tangram_article_url(raw)
    assert parsed == {
        "url": f"{BASE}/{ARTICLE_ID}",
        "heading": "中文 標題",
        "tangram_id": ARTICLE_ID,
    }


def test_markdownviewer_open_url_round_trip_with_mode():
    path = r"C:\docs\筆記 a.md"
    for mode in ("preview", "source"):
        url = build_markdownviewer_open_url(
            path, heading="中文 標題", mode=mode
        )
        assert parse_open_target(url) == (
            path, {"heading": "中文 標題", "mode": mode}
        )
        line_url = build_markdownviewer_open_url(path, line=12, mode=mode)
        assert parse_open_target(line_url) == (path, {"line": 12, "mode": mode})
        mode_only = build_markdownviewer_open_url(path, mode=mode)
        assert parse_open_target(mode_only) == (path, {"mode": mode})
        assert parse_open_url(mode_only) == path


def test_parse_open_target_keeps_legacy_shape_without_mode():
    path = r"C:\docs\a.md"
    url = "markdownviewer://open?path=" + quote(path, safe="")
    assert parse_open_target(url) == (path, None)
    heading = url + "&heading=" + quote("中文 標題")
    assert parse_open_target(heading) == (path, {"heading": "中文 標題"})
    line = url + "&line=42"
    assert parse_open_target(line) == (path, {"line": 42})


def test_parse_open_target_ignores_unknown_params_and_bad_mode():
    path = r"C:\docs\a.md"
    url = (
        "markdownviewer://open?path=" + quote(path, safe="")
        + "&foo=1&mode=wysiwyg&bar=2"
    )
    assert parse_open_target(url) == (path, None)
    still_safe = url + "&heading=" + quote("Title")
    assert parse_open_target(still_safe) == (path, {"heading": "Title"})


def test_parse_open_target_mode_does_not_relax_path_rules():
    assert parse_open_target(
        "markdownviewer://open?path=" + quote(r"C:\x\..\a.md", safe="")
        + "&mode=preview"
    ) is None
    assert parse_open_target(
        "markdownviewer://open?path=" + quote(r"\\server\share\a.md", safe="")
        + "&mode=source"
    ) is None
    assert parse_open_target(
        "markdownviewer://open?path=" + quote(r"C:\x\a.exe", safe="")
        + "&mode=preview"
    ) is None


def test_suggest_heading_exact_slug_and_nearest():
    headings = ["Overview", "Install Guide", "疑難排解"]
    assert suggest_heading("overview", headings) == "Overview"
    assert suggest_heading("Install-Guide", headings) == "Install Guide"
    assert suggest_heading("Instal Guide", headings) == "Install Guide"
    assert suggest_heading("完全無關的標題 xyz", headings) is None
    assert suggest_heading("", headings) is None
    assert suggest_heading("Overview", []) is None


def test_frontmatter_update_preserves_body_bytes():
    body = "# 中文\r\nline\ntrailing  \r\n"
    raw = (
        "---\r\n# keep comment\r\ntitle: old\r\n---\r\n" + body
    ).encode("utf-8")
    updated = update_tangram_properties(
        raw,
        tangram_id=ARTICLE_ID,
        tangram_url=f"{BASE}/{ARTICLE_ID}",
    )
    parsed = PropertiesDocument.parse(updated)
    original = PropertiesDocument.parse(raw)
    assert parsed.values["tangram_id"] == ARTICLE_ID
    assert parsed.values["tangram_url"] == f"{BASE}/{ARTICLE_ID}"
    assert parsed.values["title"] == "old"
    assert parsed.body_bytes == original.body_bytes == body.encode("utf-8")
    assert b"# keep comment\r\n" in updated
    props = read_tangram_properties(updated)
    assert props["tangram_id"] == ARTICLE_ID
    assert tangram_url_for_document(updated, BASE) == f"{BASE}/{ARTICLE_ID}"


def test_frontmatter_update_on_plain_note_keeps_entire_body():
    raw = b"# title\r\n\ntext  \n"
    updated = update_tangram_properties(raw, tangram_id=ARTICLE_ID)
    parsed = PropertiesDocument.parse(updated)
    assert parsed.body_bytes == raw
    assert parsed.values["tangram_id"] == ARTICLE_ID


def test_update_tangram_properties_rejects_unsafe_url():
    raw = b"---\ntitle: n\n---\nbody\n"
    with pytest.raises(ValueError):
        update_tangram_properties(raw, tangram_url="javascript:alert(1)")
    with pytest.raises(ValueError):
        update_tangram_properties(raw, tangram_url="file:///C:/a.md")
