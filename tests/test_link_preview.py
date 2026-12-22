"""Wiki / internal link hover preview: path safety, sanitizer, and host payload."""

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings

from app.annotation_bridge import AnnotationBridge
from app.link_preview import (
    DEFAULT_HOVER_MODE,
    HOVER_MODE_KEY,
    MAX_FILE_BYTES,
    allowed_preview_roots,
    build_preview_payload,
    is_rejected_raw_target,
    load_hover_mode,
    normalize_hover_mode,
    render_preview_fragment,
    resolve_preview_target,
    sanitize_preview_html,
    save_hover_mode,
    snippet_markdown,
    validate_preview_path,
)
from app.links import LinkIndex


def _note(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def test_unc_and_device_targets_are_rejected():
    for raw in (
        r"\\server\share\note.md",
        "//server/share/note.md",
        r"\\?\UNC\server\share\note.md",
        r"\\.\C:\note.md",
        "file://server/share/note.md",
        "javascript:alert(1)",
    ):
        assert is_rejected_raw_target(raw)


def test_dotdot_traversal_is_rejected_even_if_it_resolves_inside_vault(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    note = _note(vault, "inside.md", "# Inside\nhello")
    sneaky = vault / "sub" / ".." / "inside.md"
    (vault / "sub").mkdir()
    assert validate_preview_path(sneaky, [vault]) is None
    assert resolve_preview_target(
        "../inside.md", current_file=vault / "sub" / "from.md", vault_roots=[vault]
    ) is None
    assert note.exists()


def test_symlink_escape_outside_allowed_roots_is_rejected(tmp_path):
    vault = tmp_path / "vault"
    outside = tmp_path / "outside"
    vault.mkdir()
    outside.mkdir()
    secret = _note(outside, "secret.md", "# Secret\nnope")
    link = vault / "escape.md"
    try:
        link.symlink_to(secret)
    except OSError:
        pytest.skip("symlinks are unavailable")
    assert validate_preview_path(link, [vault]) is None


def test_only_markdown_inside_vault_or_current_folder_is_readable(tmp_path):
    vault = tmp_path / "vault"
    other = tmp_path / "other"
    vault.mkdir()
    other.mkdir()
    allowed = _note(vault, "ok.md", "# Ok\nbody")
    denied = _note(other, "no.md", "# No\nbody")
    text = vault / "notes.txt"
    text.write_text("plain", encoding="utf-8")
    assert validate_preview_path(allowed, [vault]) == allowed.resolve()
    assert validate_preview_path(denied, [vault]) is None
    assert validate_preview_path(text, [vault]) is None


def test_oversized_files_are_rejected(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    huge = vault / "huge.md"
    huge.write_bytes(b"# x\n" + b"a" * (MAX_FILE_BYTES + 10))
    assert validate_preview_path(huge, [vault]) is None


def test_wiki_and_relative_markdown_hrefs_resolve_inside_vault(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    current = _note(vault, "from.md", "see [[Target]] and [rel](Target.md)")
    target = _note(vault, "Target.md", "# Target\npreview body")
    index = LinkIndex()
    index.build([(current, current.read_text(encoding="utf-8")),
                 (target, target.read_text(encoding="utf-8"))])
    wiki = resolve_preview_target(
        "https://markdown-viewer.invalid/wikilink/Target",
        current_file=current,
        vault_roots=[vault],
        link_index=index,
    )
    relative = resolve_preview_target(
        "Target.md#Target",
        current_file=current,
        vault_roots=[vault],
        link_index=index,
    )
    assert wiki is not None and wiki[0] == target.resolve()
    assert relative is not None and relative[0] == target.resolve()
    assert relative[1] == "Target"


def test_preview_html_strips_scripts_handlers_and_unsafe_urls():
    dirty = (
        '<p onclick="alert(1)">Hi</p>'
        "<script>alert(2)</script>"
        '<a href="javascript:alert(3)">x</a>'
        '<img src="x" onerror="alert(4)">'
        "<p>Safe</p>"
    )
    clean = sanitize_preview_html(dirty)
    assert "script" not in clean.lower()
    assert "onclick" not in clean.lower()
    assert "javascript:" not in clean.lower()
    assert "onerror" not in clean.lower()
    assert "Safe" in clean
    rendered = render_preview_fragment("# Title\n\nHello **world**\n\n<script>bad()</script>")
    assert "<script" not in rendered.lower()
    assert "Title" in rendered
    assert "world" in rendered


def test_snippet_is_bounded_and_can_start_at_heading():
    text = "# One\nalpha\n\n# Two\n" + ("word " * 800)
    snippet = snippet_markdown(text, "Two")
    assert snippet.startswith("# Two")
    assert len(snippet) < len(text)
    assert snippet.endswith("…")


def test_host_payload_never_reads_rejected_paths(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    current = _note(vault, "from.md", "[[Missing]]")
    payload = build_preview_payload(
        r"\\server\share\secret.md",
        current_file=current,
        vault_roots=[vault],
    )
    assert payload["ok"] is False
    ok = build_preview_payload(
        "from.md",
        current_file=current,
        vault_roots=[vault],
    )
    assert ok["ok"] is True
    assert "from" in ok["title"]
    assert "<script" not in ok["html"].lower()


def test_hover_mode_defaults_and_persists(tmp_path):
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    assert load_hover_mode(settings) == DEFAULT_HOVER_MODE
    assert save_hover_mode("hover", settings) == "hover"
    assert load_hover_mode(settings) == "hover"
    settings.setValue(HOVER_MODE_KEY, "nope")
    assert normalize_hover_mode(settings.value(HOVER_MODE_KEY)) == DEFAULT_HOVER_MODE


def test_bridge_slot_returns_json_and_fails_closed():
    bridge = AnnotationBridge()
    assert json.loads(bridge.requestLinkPreview("note.md"))["ok"] is False
    bridge.set_link_preview_handler(lambda href: {"ok": True, "title": href, "html": "<p>x</p>"})
    payload = bridge.requestLinkPreview("Target.md")
    assert "Target.md" in payload
    assert "<p>x</p>" in payload


def test_bridge_preview_exception_uses_fixed_error_and_hides_paths():
    bridge = AnnotationBridge()

    def boom(_href):
        raise OSError(r"C:\Users\secret\vault\note.md: permission denied")

    bridge.set_link_preview_handler(boom)
    raw = bridge.requestLinkPreview("note.md")
    payload = json.loads(raw)
    assert payload == {"ok": False, "error": "preview_unavailable"}
    assert "C:\\Users" not in raw
    assert "secret" not in raw
    assert "permission denied" not in raw
    assert "note.md" not in raw


def test_allowed_roots_include_current_folder(tmp_path):
    current = tmp_path / "notes" / "a.md"
    current.parent.mkdir()
    current.write_text("# A", encoding="utf-8")
    roots = allowed_preview_roots(current, [tmp_path / "vault"])
    assert current.parent.resolve() in roots
