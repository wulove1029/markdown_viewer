"""Portable single-file HTML export for rendered Markdown.

The output is a self-contained ``.html`` document: no ``<base>`` tag, no
``file://`` URLs, and no local absolute paths. Image bytes are loaded only
through :mod:`app.export_image_fetch`. Mermaid and KaTeX assets are inlined
only when the document actually uses them.
"""

from __future__ import annotations

import base64
import html
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from .export_image_fetch import (
    RemoteImageBudget,
    is_blocked_local_image_src,
    load_image_bytes,
)
from .md_converter import convert_text
from .web_security import PREVIEW_CSP, csp_meta, is_network_path_link

log = logging.getLogger(__name__)

IMAGE_RAW_LIMIT_BYTES = 5 * 1024 * 1024
IMAGE_TOTAL_BUDGET_BYTES = 25 * 1024 * 1024
OUTPUT_WARN_BYTES = 50 * 1024 * 1024
DOWNSCALE_MAX_EDGE = 2000
JPEG_QUALITY = 82
REMOTE_FETCH_MAX_IMAGE_BYTES = 32 * 1024 * 1024

_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
_MERMAID_JS = _ASSETS_DIR / "mermaid.min.js"
_KATEX_DIR = _ASSETS_DIR / "katex"
_KATEX_JS = _KATEX_DIR / "katex.min.js"
_KATEX_CSS = _KATEX_DIR / "katex.min.css"
_KATEX_FONTS = _KATEX_DIR / "fonts"

_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})
_URL_ATTRS = frozenset({
    "href", "src", "poster", "data", "cite", "action", "formaction",
    "xlink:href", "srcset",
})
_SKIP_TAGS = frozenset({"base"})
_CSS_FONT_URL = re.compile(
    r"""url\(\s*(['"]?)(?:\./)?fonts/([^'")]+)\1\s*\)(?:\s*format\(\s*(['"]?)([^'")]+)\3\s*\))?""",
    re.IGNORECASE,
)
_ABS_WIN = re.compile(r"^[A-Za-z]:[\\/]")
_SCRIPT_CLOSE = re.compile(r"</script", re.IGNORECASE)
_PLACEHOLDER_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="80">'
    '<rect width="100%" height="100%" fill="#eef0f3"/>'
    '<text x="16" y="46" fill="#515760" font-size="16" '
    'font-family="sans-serif">Image unavailable</text></svg>'
)
PLACEHOLDER_SRC = "data:image/svg+xml;base64," + base64.b64encode(
    _PLACEHOLDER_SVG.encode("utf-8")
).decode("ascii")

CancelCheck = Callable[[], bool]
WarnCallback = Callable[[str], None]


class PortableExportCancelled(Exception):
    """Raised when a portable HTML export is cancelled before the replace."""


@dataclass
class PortableExportReport:
    """What the portable exporter embedded, skipped, or had to warn about."""

    blocked_images: list[str] = field(default_factory=list)
    missing_images: list[str] = field(default_factory=list)
    remote_images_kept: list[str] = field(default_factory=list)
    remote_images_failed: list[str] = field(default_factory=list)
    downscaled_images: list[str] = field(default_factory=list)
    budget_images: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    output_bytes: int = 0
    embedded_image_bytes: int = 0
    cancelled: bool = False

    def as_warnings(self) -> list[str]:
        items = list(self.warnings)
        for src in self.blocked_images:
            items.append(f"blocked image: {src}")
        for src in self.missing_images:
            items.append(f"missing image: {src}")
        for src in self.remote_images_kept:
            items.append(f"remote image kept: {src}")
        for src in self.remote_images_failed:
            items.append(f"remote image failed: {src}")
        for src in self.downscaled_images:
            items.append(f"downscaled image: {src}")
        for src in self.budget_images:
            items.append(f"image budget exceeded: {src}")
        return items


def escape_inline_script(source: str) -> str:
    """Keep ``</script`` inside an inline script from closing the tag."""
    return _SCRIPT_CLOSE.sub(r"<\\/script", source)


def build_portable_html(
    rendered_html: str,
    *,
    base_dir: str | Path | None = None,
    embed_remote_images: bool = False,
    cancel: CancelCheck | None = None,
    on_warning: WarnCallback | None = None,
    remote_budget: RemoteImageBudget | None = None,
) -> tuple[str, PortableExportReport]:
    """Rewrite *rendered_html* into a portable single-file document."""
    _check_cancel(cancel)
    report = PortableExportReport()
    scanner = _ScanParser()
    scanner.feed(rendered_html)
    scanner.close()

    budget = remote_budget
    if embed_remote_images and budget is None:
        budget = RemoteImageBudget(
            max_bytes=IMAGE_TOTAL_BUDGET_BYTES,
            max_image_bytes=REMOTE_FETCH_MAX_IMAGE_BYTES,
        )

    state = _RewriteState(
        base_dir=Path(base_dir) if base_dir is not None else None,
        embed_remote_images=embed_remote_images,
        cancel=cancel,
        report=report,
        remote_budget=budget,
        has_mermaid=scanner.has_mermaid,
        has_math=scanner.has_math,
    )
    rewriter = _RewriteParser(state)
    rewriter.feed(rendered_html)
    rewriter.close()
    html_out = rewriter.output()
    html_out = _ensure_runtime_assets(html_out, state)
    html_out = _ensure_csp(html_out)
    _check_cancel(cancel)
    encoded = html_out.encode("utf-8")
    report.output_bytes = len(encoded)
    if report.output_bytes > OUTPUT_WARN_BYTES:
        message = (
            f"portable HTML output is {report.output_bytes} bytes "
            f"(over {OUTPUT_WARN_BYTES} byte warning threshold)"
        )
        report.warnings.append(message)
        if on_warning is not None:
            on_warning(message)
        log.warning(message)
    return html_out, report


def export_markdown_to_portable_html(
    text: str,
    dest: str | Path,
    *,
    base_dir: str | Path | None = None,
    title: str = "preview",
    theme: str = "light",
    embed_remote_images: bool = False,
    cancel: CancelCheck | None = None,
    on_warning: WarnCallback | None = None,
) -> PortableExportReport:
    """Render Markdown *text* and write a portable HTML file to *dest*."""
    _check_cancel(cancel)
    rendered, _headings = convert_text(text, theme=theme, title=title)
    html_out, report = build_portable_html(
        rendered,
        base_dir=base_dir,
        embed_remote_images=embed_remote_images,
        cancel=cancel,
        on_warning=on_warning,
    )
    write_portable_html(dest, html_out, cancel=cancel)
    report.output_bytes = Path(dest).stat().st_size
    return report


def write_portable_html(
    dest: str | Path,
    html_text: str,
    *,
    cancel: CancelCheck | None = None,
) -> None:
    """Write *html_text* to *dest* via a temp file and ``os.replace``."""
    path = Path(dest)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.portable.tmp")
    try:
        _check_cancel(cancel)
        tmp.write_text(html_text, encoding="utf-8", newline="\n")
        _check_cancel(cancel)
        os.replace(tmp, path)
    except Exception:
        _delete_temp(tmp)
        raise
    finally:
        _delete_temp(tmp)


def _delete_temp(tmp: Path) -> None:
    try:
        tmp.unlink(missing_ok=True)
    except OSError:
        log.warning("Could not remove temporary portable HTML %s", tmp, exc_info=True)


def _check_cancel(cancel: CancelCheck | None) -> None:
    if cancel is not None and cancel():
        raise PortableExportCancelled("portable HTML export cancelled")


def _ensure_csp(document: str) -> str:
    if "Content-Security-Policy" in document:
        return document
    meta = csp_meta(PREVIEW_CSP)
    lowered = document.lower()
    head = lowered.find("<head")
    if head >= 0:
        close = document.find(">", head)
        if close >= 0:
            return document[: close + 1] + meta + document[close + 1 :]
    return meta + document


def _ensure_runtime_assets(document: str, state: _RewriteState) -> str:
    extras: list[str] = []
    if state.has_mermaid and not state.embedded_mermaid:
        extras.append(_inline_script(_read_asset_text(_MERMAID_JS)))
        state.embedded_mermaid = True
    if state.has_math and not state.embedded_katex_js:
        extras.append(_inline_script(_read_asset_text(_KATEX_JS)))
        state.embedded_katex_js = True
    if state.has_math and not state.embedded_katex_css:
        style = f"<style>{_portable_katex_css()}</style>"
        lowered = document.lower()
        head_close = lowered.find("</head>")
        if head_close >= 0:
            document = document[:head_close] + style + document[head_close:]
        else:
            extras.insert(0, style)
        state.embedded_katex_css = True
    if not extras:
        return document
    blob = "".join(extras)
    lowered = document.lower()
    body_close = lowered.rfind("</body>")
    if body_close >= 0:
        return document[:body_close] + blob + document[body_close:]
    return document + blob


def _inline_script(source: str) -> str:
    return f"<script>{escape_inline_script(source)}</script>"


def _read_asset_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _portable_katex_css() -> str:
    css = _KATEX_CSS.read_text(encoding="utf-8")

    def replace(match: re.Match[str]) -> str:
        filename = match.group(2)
        fmt = (match.group(4) or "").lower()
        if not filename.lower().endswith(".woff2") and fmt != "woff2":
            return ""
        font_path = _KATEX_FONTS / Path(filename).name
        if not font_path.is_file() or font_path.suffix.lower() != ".woff2":
            return ""
        payload = base64.b64encode(font_path.read_bytes()).decode("ascii")
        return f'url("data:font/woff2;base64,{payload}") format("woff2")'

    rewritten = _CSS_FONT_URL.sub(replace, css)
    rewritten = re.sub(r",\s*,+", ",", rewritten)
    rewritten = rewritten.replace("src:,", "src:")
    rewritten = rewritten.replace(",}", "}")
    return rewritten


class _ScanParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.has_mermaid = False
        self.has_math = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._inspect(tag, attrs)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._inspect(tag, attrs)

    def _inspect(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        mapping = {name.lower(): (value or "") for name, value in attrs}
        classes = mapping.get("class", "")
        class_tokens = classes.split()
        if "mermaid" in class_tokens:
            self.has_mermaid = True
        if "math" in class_tokens or "katex" in class_tokens:
            self.has_math = True
        src = mapping.get("src", "") + " " + mapping.get("href", "")
        lowered = src.lower()
        if "mermaid.min.js" in lowered:
            self.has_mermaid = True
        if "katex.min.js" in lowered or "katex.min.css" in lowered:
            self.has_math = True


@dataclass
class _RewriteState:
    base_dir: Path | None
    embed_remote_images: bool
    cancel: CancelCheck | None
    report: PortableExportReport
    remote_budget: RemoteImageBudget | None
    has_mermaid: bool
    has_math: bool
    embedded_mermaid: bool = False
    embedded_katex_js: bool = False
    embedded_katex_css: bool = False
    image_bytes: int = 0
    skip_until: str | None = None
    skip_depth: int = 0
    in_raw: str | None = None


class _RewriteParser(HTMLParser):
    def __init__(self, state: _RewriteState) -> None:
        super().__init__(convert_charrefs=False)
        self.state = state
        self._chunks: list[str] = []

    def output(self) -> str:
        return "".join(self._chunks)

    def handle_decl(self, decl: str) -> None:
        if self.state.skip_until:
            return
        self._chunks.append(f"<!{decl}>")

    def handle_comment(self, data: str) -> None:
        if self.state.skip_until:
            return
        self._chunks.append(f"<!--{data}-->")

    def handle_pi(self, data: str) -> None:
        if self.state.skip_until:
            return
        self._chunks.append(f"<?{data}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, closed=True)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, closed=tag.lower() in _VOID_TAGS)

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if self.state.skip_until:
            if lowered == self.state.skip_until:
                self.state.skip_depth -= 1
                if self.state.skip_depth <= 0:
                    self.state.skip_until = None
                    self.state.skip_depth = 0
            elif lowered not in _VOID_TAGS:
                self.state.skip_depth += 0
            return
        if self.state.in_raw == lowered:
            self.state.in_raw = None
        if lowered in _VOID_TAGS:
            return
        self._chunks.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self.state.skip_until:
            return
        self._chunks.append(data)

    def handle_entityref(self, name: str) -> None:
        if self.state.skip_until:
            return
        self._chunks.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self.state.skip_until:
            return
        self._chunks.append(f"&#{name};")

    def _start(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
        *,
        closed: bool,
    ) -> None:
        _check_cancel(self.state.cancel)
        lowered = tag.lower()
        if self.state.skip_until:
            if not closed and lowered == self.state.skip_until:
                self.state.skip_depth += 1
            return
        mapping = [(name, value) for name, value in attrs]
        attr_map = {name.lower(): (value or "") for name, value in mapping}

        if lowered in _SKIP_TAGS:
            return

        if lowered == "script":
            replacement = self._script_replacement(attr_map)
            if replacement is not None:
                self._chunks.append(replacement)
                if not closed:
                    self.state.skip_until = "script"
                    self.state.skip_depth = 1
                return
            if _is_local_asset_url(attr_map.get("src", "")):
                if not closed:
                    self.state.skip_until = "script"
                    self.state.skip_depth = 1
                return

        if lowered == "link":
            replacement = self._link_replacement(attr_map)
            if replacement is not None:
                self._chunks.append(replacement)
                return
            href = attr_map.get("href", "")
            if _is_local_asset_url(href) or _is_file_url(href):
                return

        rewritten = self._rewrite_attrs(lowered, mapping)
        self._chunks.append(_format_tag(tag, rewritten, closed=closed))
        if not closed and lowered in {"script", "style"}:
            self.state.in_raw = lowered

    def _script_replacement(self, attr_map: dict[str, str]) -> str | None:
        src = attr_map.get("src", "")
        if not src:
            return None
        name = _asset_name(src)
        if name == "mermaid.min.js":
            if not self.state.has_mermaid:
                return ""
            self.state.embedded_mermaid = True
            return _inline_script(_read_asset_text(_MERMAID_JS))
        if name == "katex.min.js":
            if not self.state.has_math:
                return ""
            self.state.embedded_katex_js = True
            return _inline_script(_read_asset_text(_KATEX_JS))
        return None

    def _link_replacement(self, attr_map: dict[str, str]) -> str | None:
        href = attr_map.get("href", "")
        if _asset_name(href) != "katex.min.css":
            return None
        if not self.state.has_math:
            return ""
        self.state.embedded_katex_css = True
        return f"<style>{_portable_katex_css()}</style>"

    def _rewrite_attrs(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> list[tuple[str, str | None]]:
        rewritten: list[tuple[str, str | None]] = []
        for name, value in attrs:
            if value is None:
                rewritten.append((name, value))
                continue
            key = name.lower()
            if tag == "img" and key == "src":
                rewritten.append((name, self._rewrite_image_src(value)))
                continue
            if tag == "img" and key == "srcset":
                rewritten.append((name, self._rewrite_srcset(value)))
                continue
            if key in _URL_ATTRS:
                rewritten.append((name, _sanitize_url(value)))
                continue
            rewritten.append((name, value))
        return rewritten

    def _rewrite_srcset(self, value: str) -> str:
        parts: list[str] = []
        for item in value.split(","):
            piece = item.strip()
            if not piece:
                continue
            bits = piece.split()
            src = self._rewrite_image_src(bits[0])
            parts.append(" ".join([src, *bits[1:]]))
        return ", ".join(parts)

    def _rewrite_image_src(self, src: str) -> str:
        _check_cancel(self.state.cancel)
        raw = html.unescape(src).strip()
        if not raw:
            return PLACEHOLDER_SRC
        if raw.startswith("data:"):
            return raw
        if _is_http_url(raw):
            return self._remote_image(raw)
        if _is_blocked_image_src(raw, self.state.base_dir):
            self.state.report.blocked_images.append(raw)
            return PLACEHOLDER_SRC
        local_src = _local_image_src(raw)
        data = load_image_bytes(local_src, self.state.base_dir, None)
        if data is None:
            self.state.report.missing_images.append(raw)
            return PLACEHOLDER_SRC
        return self._embed_image_bytes(raw, data)

    def _remote_image(self, src: str) -> str:
        if not self.state.embed_remote_images:
            self.state.report.remote_images_kept.append(src)
            return src
        data = load_image_bytes(src, self.state.base_dir, self.state.remote_budget)
        if data is None:
            self.state.report.remote_images_failed.append(src)
            return PLACEHOLDER_SRC
        return self._embed_image_bytes(src, data)

    def _embed_image_bytes(self, src: str, data: bytes) -> str:
        payload, mime, downscaled = _prepare_image_bytes(data)
        if payload is None or mime is None:
            self.state.report.missing_images.append(src)
            return PLACEHOLDER_SRC
        if downscaled:
            self.state.report.downscaled_images.append(src)
        if self.state.image_bytes + len(payload) > IMAGE_TOTAL_BUDGET_BYTES:
            self.state.report.budget_images.append(src)
            return PLACEHOLDER_SRC
        self.state.image_bytes += len(payload)
        self.state.report.embedded_image_bytes = self.state.image_bytes
        encoded = base64.b64encode(payload).decode("ascii")
        return f"data:{mime};base64,{encoded}"


def _prepare_image_bytes(data: bytes) -> tuple[bytes | None, str | None, bool]:
    mime = _sniff_mime(data)
    if len(data) <= IMAGE_RAW_LIMIT_BYTES:
        return data, mime or "application/octet-stream", False
    converted = _downscale_image(data)
    if converted is None:
        return None, None, False
    payload, out_mime = converted
    return payload, out_mime, True


def _downscale_image(data: bytes) -> tuple[bytes, str] | None:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    from PySide6.QtGui import QImage

    image = QImage.fromData(data)
    if image.isNull():
        return None
    long_edge = max(image.width(), image.height())
    if long_edge > DOWNSCALE_MAX_EDGE:
        image = image.scaled(
            DOWNSCALE_MAX_EDGE,
            DOWNSCALE_MAX_EDGE,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    has_alpha = image.hasAlphaChannel()
    fmt = "PNG" if has_alpha else "JPEG"
    mime = "image/png" if has_alpha else "image/jpeg"
    blob = QByteArray()
    buffer = QBuffer(blob)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    quality = -1 if has_alpha else JPEG_QUALITY
    if not image.save(buffer, fmt, quality):
        return None
    return bytes(blob.data()), mime


def _sniff_mime(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"BM"):
        return "image/bmp"
    if data.lstrip().startswith(b"<svg") or data.lstrip().startswith(b"<?xml"):
        return "image/svg+xml"
    return None


def _is_http_url(src: str) -> bool:
    lowered = src.lstrip()[:8].lower()
    return lowered.startswith("http://") or lowered.startswith("https://")


def _is_file_url(src: str) -> bool:
    value = unquote(src or "").replace("\t", "").replace("\n", "").replace("\r", "")
    return value.lstrip().lower().startswith("file:")


def _is_local_asset_url(src: str) -> bool:
    if not src:
        return False
    if _is_file_url(src) or _looks_absolute_local(src):
        return True
    return False


def _looks_absolute_local(src: str) -> bool:
    value = unquote(src or "").strip()
    if not value or _is_http_url(value) or value.startswith("data:"):
        return False
    if value.startswith("//") or value.startswith("\\\\"):
        return True
    if _ABS_WIN.match(value):
        return True
    if value.startswith("/") and not value.startswith("//"):
        return True
    return False


def _asset_name(src: str) -> str:
    value = unquote(src or "").replace("\\", "/")
    if _is_file_url(value):
        parsed = urlparse(value)
        value = url2pathname(parsed.path)
    return Path(value).name.lower()


def _local_image_src(src: str) -> str:
    if _is_file_url(src):
        parsed = urlparse(src)
        return url2pathname(unquote(parsed.path))
    return src


def _is_blocked_image_src(src: str, base_dir: Path | None) -> bool:
    if is_blocked_local_image_src(src) or is_network_path_link(src):
        return True
    local = _local_image_src(src)
    if is_blocked_local_image_src(local) or is_network_path_link(local):
        return True
    path = Path(local)
    if not path.is_absolute() and base_dir is not None:
        path = base_dir / local
    try:
        resolved = path.resolve()
    except OSError:
        return True
    resolved_text = str(resolved)
    if resolved_text.startswith("\\\\") or resolved_text.startswith("//"):
        return True
    if is_network_path_link(resolved_text):
        return True
    try:
        uri = resolved.as_uri()
    except ValueError:
        uri = ""
    return bool(uri) and is_network_path_link(uri)


def _sanitize_url(value: str) -> str:
    raw = html.unescape(value).strip()
    if not raw or raw.startswith(("#", "data:", "mailto:", "http://", "https://")):
        return value
    if _is_file_url(raw) or _looks_absolute_local(raw) or is_network_path_link(raw):
        return ""
    return value


def _escape_attr(value: str) -> str:
    """Escape an attribute value without rewriting apostrophes in CSP text."""
    return (
        value.replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _format_tag(
    tag: str,
    attrs: list[tuple[str, str | None]],
    *,
    closed: bool,
) -> str:
    parts = [tag]
    for name, value in attrs:
        if value is None:
            parts.append(name)
        else:
            parts.append(f'{name}="{_escape_attr(value)}"')
    inner = " ".join(parts)
    if closed and tag.lower() not in _VOID_TAGS:
        return f"<{inner} />"
    return f"<{inner}>"
