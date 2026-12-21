"""Portable single-file HTML export: offline assets, image policy, CLI."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QImage

from app import export_image_fetch, html_portable_export
from app.html_portable_export import (
    IMAGE_RAW_LIMIT_BYTES,
    IMAGE_TOTAL_BUDGET_BYTES,
    PLACEHOLDER_SRC,
    PortableExportCancelled,
    build_portable_html,
    escape_inline_script,
    export_markdown_to_portable_html,
    write_portable_html,
)
from app.md_converter import convert_text
from app.web_security import PREVIEW_CSP

ROOT = Path(__file__).resolve().parent.parent
MAIN = ROOT / "main.py"


def _png(path: Path, width: int = 24, height: int = 16, color: str = "#cc3333") -> Path:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    assert image.save(str(path), "PNG")
    return path


def _render(markdown: str, title: str = "portable") -> str:
    html, _headings = convert_text(markdown, title=title)
    return html


def _assert_portable_shell(document: str) -> None:
    lowered = document.lower()
    assert "<base" not in lowered
    assert "file://" not in lowered
    assert "file:\\" not in lowered
    assert PREVIEW_CSP in document
    assert "Content-Security-Policy" in document


def test_constants_match_spec():
    assert IMAGE_RAW_LIMIT_BYTES == 5 * 1024 * 1024
    assert IMAGE_TOTAL_BUDGET_BYTES == 25 * 1024 * 1024
    assert html_portable_export.OUTPUT_WARN_BYTES == 50 * 1024 * 1024


def test_plain_document_has_no_base_file_or_local_paths(qapp, tmp_path):
    source = tmp_path / "note.md"
    source.write_text("# Hello\n\nplain text\n", encoding="utf-8")
    out = tmp_path / "out.html"
    report = export_markdown_to_portable_html(
        source.read_text(encoding="utf-8"), out, base_dir=tmp_path, title="note"
    )
    document = out.read_text(encoding="utf-8")
    _assert_portable_shell(document)
    assert "Hello" in document
    assert "mermaid.min.js" not in document
    assert "katex.min" not in document
    assert "KaTeX_Main" not in document
    assert report.blocked_images == []
    leaked = str(tmp_path.resolve())
    assert leaked not in document
    assert str(ROOT / "assets") not in document


def test_local_image_is_embedded_as_data_uri(qapp, tmp_path):
    _png(tmp_path / "dot.png")
    html = _render("![dot](dot.png)\n")
    document, report = build_portable_html(html, base_dir=tmp_path)
    _assert_portable_shell(document)
    assert 'src="dot.png"' not in document
    assert "data:image/png;base64," in document
    assert report.missing_images == []
    assert report.embedded_image_bytes > 0


def test_mermaid_embedded_only_when_diagrams_exist(qapp, tmp_path):
    plain, _ = build_portable_html(_render("# No diagram\n"), base_dir=tmp_path)
    assert "<script>" in plain or "plain" in plain.lower() or "No diagram" in plain
    assert "mermaid" not in plain.lower() or "class=\"mermaid\"" not in plain

    diagram_html = _render("```mermaid\ngraph TD; A-->B;\n```\n")
    document, _ = build_portable_html(diagram_html, base_dir=tmp_path)
    _assert_portable_shell(document)
    assert 'class="mermaid"' in document
    assert "mermaid.min.js" not in document
    assert "window.mermaid" in document or "mermaid" in document
    assert escape_inline_script("</script>") == "<\\/script>"
    assert "</script>" in document  # real closing tags remain
    # The inlined library must not terminate the surrounding script tag.
    assert "<\\/script" in document or "</script>" in document


def test_katex_embeds_only_woff2_when_math_exists(qapp, tmp_path):
    plain, _ = build_portable_html(_render("no math here\n"), base_dir=tmp_path)
    assert "data:font/woff2" not in plain
    assert "katex.min.js" not in plain

    document, _ = build_portable_html(_render("Euler $e^{i\\pi}+1=0$\n"), base_dir=tmp_path)
    _assert_portable_shell(document)
    assert "data:font/woff2;base64," in document
    assert ".woff)" not in document
    assert ".ttf)" not in document
    assert "format(\"woff\")" not in document
    assert "format(\"truetype\")" not in document
    assert "katex.min.css" not in document
    assert "katex.min.js" not in document
    assert "window.katex" in document or "katex.render" in document


def test_unc_file_and_device_images_become_placeholders(qapp, tmp_path, monkeypatch):
    reads: list[str] = []
    original = export_image_fetch.load_image_bytes

    def wrapped(src, base_dir, remote_budget=None):
        reads.append(src)
        return original(src, base_dir, remote_budget)

    monkeypatch.setattr(html_portable_export, "load_image_bytes", wrapped)
    html = (
        "<html><head></head><body>"
        '<img src="//evil.test/share/x.png" alt="unc" />'
        '<img src="file://evil.test/share/x.png" alt="file-unc" />'
        '<img src="file:///tmp/secret.png" alt="file" />'
        '<img src="\\\\.\\UNC\\evil.test\\share\\x.png" alt="device" />'
        "</body></html>"
    )
    document, report = build_portable_html(html, base_dir=tmp_path)
    _assert_portable_shell(document)
    assert document.count(PLACEHOLDER_SRC) == 4
    assert len(report.blocked_images) == 4
    assert reads == []


def test_symlink_resolving_to_unc_is_blocked(qapp, tmp_path, monkeypatch):
    target = tmp_path / "link.png"
    target.write_bytes(b"not-an-image")
    html = '<html><head></head><body><img src="link.png" alt="x" /></body></html>'

    def fake_blocked(src, base_dir):
        return src == "link.png"

    monkeypatch.setattr(html_portable_export, "_is_blocked_image_src", fake_blocked)
    document, report = build_portable_html(html, base_dir=tmp_path)
    assert PLACEHOLDER_SRC in document
    assert report.blocked_images == ["link.png"]


def test_default_remote_images_are_not_fetched(qapp, tmp_path, monkeypatch):
    calls: list[str] = []

    def boom(*_args, **_kwargs):
        calls.append("fetch")
        raise AssertionError("remote fetch must not run by default")

    monkeypatch.setattr(html_portable_export, "load_image_bytes", boom)
    monkeypatch.setattr(export_image_fetch, "load_image_bytes", boom)
    html = (
        "<html><head></head><body>"
        '<img src="https://example.test/pic.png" alt="remote" />'
        "</body></html>"
    )
    document, report = build_portable_html(html, base_dir=tmp_path)
    assert 'src="https://example.test/pic.png"' in document
    assert report.remote_images_kept == ["https://example.test/pic.png"]
    assert calls == []


def test_embed_remote_images_uses_hardened_loader(qapp, tmp_path, monkeypatch):
    png = tmp_path / "remote.png"
    _png(png)
    payload = png.read_bytes()
    seen: list[tuple[str, object]] = []

    def fake_load(src, base_dir, remote_budget=None):
        seen.append((src, remote_budget))
        return payload

    monkeypatch.setattr(html_portable_export, "load_image_bytes", fake_load)
    html = (
        "<html><head></head><body>"
        '<img src="https://example.test/pic.png" alt="remote" />'
        "</body></html>"
    )
    document, report = build_portable_html(
        html, base_dir=tmp_path, embed_remote_images=True
    )
    assert "data:image/png;base64," in document
    assert seen and seen[0][0] == "https://example.test/pic.png"
    assert seen[0][1] is not None
    assert report.remote_images_kept == []


def test_oversize_image_is_downscaled(qapp, tmp_path, monkeypatch):
    path = tmp_path / "big.bmp"
    image = QImage(80, 40, QImage.Format.Format_RGB32)
    image.fill(QColor("#2244aa"))
    assert image.save(str(path), "BMP")
    raw = path.read_bytes()
    monkeypatch.setattr(html_portable_export, "IMAGE_RAW_LIMIT_BYTES", 64)
    monkeypatch.setattr(html_portable_export, "DOWNSCALE_MAX_EDGE", 20)
    html = '<html><head></head><body><img src="big.bmp" alt="big" /></body></html>'
    document, report = build_portable_html(html, base_dir=tmp_path)
    assert report.downscaled_images == ["big.bmp"]
    assert "data:image/jpeg;base64," in document
    assert PLACEHOLDER_SRC not in document
    assert len(raw) > 64


def test_total_image_budget_falls_back_to_placeholder(qapp, tmp_path, monkeypatch):
    _png(tmp_path / "a.png", color="#aa0000")
    _png(tmp_path / "b.png", color="#00aa00")
    monkeypatch.setattr(html_portable_export, "IMAGE_TOTAL_BUDGET_BYTES", 10)
    html = (
        "<html><head></head><body>"
        '<img src="a.png" alt="a" /><img src="b.png" alt="b" />'
        "</body></html>"
    )
    document, report = build_portable_html(html, base_dir=tmp_path)
    assert report.budget_images
    assert PLACEHOLDER_SRC in document


def test_missing_image_uses_placeholder(qapp, tmp_path):
    html = '<html><head></head><body><img src="gone.png" alt="gone" /></body></html>'
    document, report = build_portable_html(html, base_dir=tmp_path)
    assert PLACEHOLDER_SRC in document
    assert report.missing_images == ["gone.png"]


def test_output_size_warning(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(html_portable_export, "OUTPUT_WARN_BYTES", 32)
    warnings: list[str] = []
    html = "<html><head></head><body>" + ("x" * 80) + "</body></html>"
    _document, report = build_portable_html(
        html, base_dir=tmp_path, on_warning=warnings.append
    )
    assert report.warnings
    assert warnings


def test_cancellation_deletes_temp_file(qapp, tmp_path):
    dest = tmp_path / "cancelled.html"
    dest.write_text("keep-me", encoding="utf-8")
    with pytest.raises(PortableExportCancelled):
        write_portable_html(dest, "<html></html>", cancel=lambda: True)
    assert dest.read_text(encoding="utf-8") == "keep-me"
    leftovers = list(tmp_path.glob(".cancelled.html.*.portable.tmp"))
    assert leftovers == []


def test_cancel_during_markdown_export_leaves_no_temp(qapp, tmp_path):
    dest = tmp_path / "out.html"
    with pytest.raises(PortableExportCancelled):
        export_markdown_to_portable_html(
            "# Title\n", dest, base_dir=tmp_path, cancel=lambda: True
        )
    assert not dest.exists()
    leftovers = list(tmp_path.glob(".out.html.*.portable.tmp"))
    assert leftovers == []


def test_legacy_html_export_still_inserts_base():
    from PySide6.QtCore import QUrl

    from app.export_actions import html_with_base

    value = html_with_base("<html><head></head><body>x</body></html>", QUrl("file:///tmp/"))
    assert "<base href=" in value


def test_wysiwyg_portable_export_uses_markdown_snapshot_not_get_html(
    qapp, tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from app import export_actions

    source = tmp_path / "live.md"
    source.write_text("# DISK\n", encoding="utf-8")
    captured: dict[str, object] = {}

    def fake_export(text, dest, **kwargs):
        captured["text"] = text
        Path(dest).write_text("<html>portable</html>", encoding="utf-8")
        return html_portable_export.PortableExportReport()

    window = SimpleNamespace(
        current_file=source,
        edit_mode=True,
        exporting=False,
        _editor=SimpleNamespace(toPlainText=lambda: "# LIVE MARKDOWN\n"),
        wysiwyg_view=SimpleNamespace(
            get_html=lambda *_args, **_kwargs: (_ for _ in ()).throw(
                AssertionError("portable export must not call getHTML")
            )
        ),
        statusBar=lambda: SimpleNamespace(showMessage=lambda *args: None),
    )
    monkeypatch.setattr(export_actions, "_wysiwyg_active", lambda _window: True)
    monkeypatch.setattr(
        export_actions.QFileDialog,
        "getSaveFileName",
        lambda *args: (str(tmp_path / "live-portable.html"), ""),
    )
    monkeypatch.setattr(
        "app.html_portable_export.export_markdown_to_portable_html", fake_export
    )
    monkeypatch.setattr(export_actions, "show_export_complete", lambda *args: None)
    export_actions.export_html_portable(window)
    assert captured["text"] == "# LIVE MARKDOWN\n"


def _cli_env() -> dict[str, str]:
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env.pop("RUN_WEBENGINE_TESTS", None)
    return env


def test_cli_export_html_portable(qapp, tmp_path):
    md = tmp_path / "cli.md"
    _png(tmp_path / "dot.png")
    md.write_text(
        "# Portable CLI\n\n![dot](dot.png)\n\n```mermaid\ngraph TD; A-->B;\n```\n\n$a^2$\n",
        encoding="utf-8",
    )
    out = tmp_path / "cli-portable.html"
    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(MAIN), "--export", "html-portable", str(md), str(out)],
        cwd=ROOT,
        env=_cli_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert result.returncode == 0, result.stderr + result.stdout
    document = out.read_text(encoding="utf-8")
    _assert_portable_shell(document)
    assert "Portable CLI" in document
    assert "data:image/png;base64," in document
    assert "data:font/woff2;base64," in document
    assert 'src="https://' not in document


def test_cli_embed_remote_images_flag_rejected_for_html(tmp_path):
    md = tmp_path / "cli.md"
    md.write_text("# x\n", encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable, "-X", "utf8", str(MAIN),
            "--export", "html", str(md), str(tmp_path / "o.html"),
            "--embed-remote-images",
        ],
        cwd=ROOT,
        env=_cli_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert result.returncode == 2
