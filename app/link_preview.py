"""Safe wiki / internal-link hover previews for the reading pane.

The preview page never reads files itself. It asks the host for a snippet;
this module validates the target, reads a bounded Markdown file, renders it
through the existing converter body pipeline, and sanitizes the HTML.
"""

from __future__ import annotations

import json
import os
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import unquote, urlsplit

from .file_types import MARKDOWN_EXTENSIONS
from .links import LinkIndex, split_wikilink_target
from .md_converter import render_body
from .web_security import is_network_path_link

HOVER_MODE_KEY = "preview_link_hover_mode"
HOVER_MODES = ("ctrl", "hover", "off")
DEFAULT_HOVER_MODE = "ctrl"

MAX_FILE_BYTES = 256 * 1024
MAX_SNIPPET_CHARS = 2400
MAX_HTML_CHARS = 20000
MAX_HREF_CHARS = 2048

_WIKI_HTTPS = re.compile(
    r"^https://markdown-viewer\.invalid/wikilink/(.+)$", re.IGNORECASE
)
_SAFE_TAGS = frozenset({
    "p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6",
    "ul", "ol", "li", "strong", "em", "b", "i", "code", "pre",
    "blockquote", "a", "table", "thead", "tbody", "tr", "th", "td",
    "span", "div", "sup", "sub", "del", "mark",
})
_VOID_TAGS = frozenset({"br", "hr"})
_DROP_TAGS = frozenset({
    "script", "style", "iframe", "object", "embed", "link", "meta",
    "form", "input", "button", "textarea", "svg", "math", "noscript",
})
_SAFE_ATTRS = {
    "a": frozenset({"href", "title", "class"}),
    "code": frozenset({"class"}),
    "pre": frozenset({"class"}),
    "span": frozenset({"class"}),
    "div": frozenset({"class"}),
    "th": frozenset({"align"}),
    "td": frozenset({"align"}),
    "ol": frozenset({"start"}),
}


def normalize_hover_mode(value: object) -> str:
    if isinstance(value, str) and value.strip().lower() in HOVER_MODES:
        return value.strip().lower()
    return DEFAULT_HOVER_MODE


def load_hover_mode(settings=None) -> str:
    if settings is None:
        from .settings_store import settings as default_settings

        settings = default_settings()
    return normalize_hover_mode(settings.value(HOVER_MODE_KEY, DEFAULT_HOVER_MODE))


def save_hover_mode(mode: str, settings=None) -> str:
    if settings is None:
        from .settings_store import settings as default_settings

        settings = default_settings()
    normalized = normalize_hover_mode(mode)
    settings.setValue(HOVER_MODE_KEY, normalized)
    settings.sync()
    return normalized


def is_rejected_raw_target(raw: str) -> bool:
    """True for UNC, device, empty, oversized, or otherwise hostile targets."""
    if not isinstance(raw, str):
        return True
    text = raw.strip()
    if not text or len(text) > MAX_HREF_CHARS:
        return True
    if "\x00" in text:
        return True
    if is_network_path_link(text):
        return True
    collapsed = text.replace("\\", "/")
    if collapsed.startswith("//") or collapsed.startswith("\\\\"):
        return True
    lowered = collapsed.casefold()
    if lowered.startswith(("file://", "javascript:", "data:", "vbscript:")):
        return True
    return False


def _has_dotdot(path_text: str) -> bool:
    parts = path_text.replace("\\", "/").split("/")
    return any(part == ".." for part in parts)


def _resolved_root(root: Path) -> Path | None:
    try:
        if is_rejected_raw_target(str(root)):
            return None
        resolved = root.expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return None
    if is_rejected_raw_target(str(resolved)):
        return None
    return resolved


def allowed_preview_roots(
    current_file: str | Path | None,
    vault_roots: Iterable[str | Path] | None = None,
) -> list[Path]:
    """Current note folder plus configured vault roots, de-duplicated."""
    roots: list[Path] = []
    seen: set[str] = set()

    def add(candidate: str | Path | None) -> None:
        if candidate is None:
            return
        resolved = _resolved_root(Path(candidate))
        if resolved is None:
            return
        key = os.path.normcase(str(resolved))
        if key in seen:
            return
        seen.add(key)
        roots.append(resolved)

    if current_file:
        current = Path(current_file)
        add(current.parent if current.suffix else current)
    for root in vault_roots or ():
        add(root)
    return roots


def _is_within_root(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _symlink_escapes(path: Path, roots: list[Path]) -> bool:
    """Reject a symlink whose real path leaves every allowed root."""
    try:
        real = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return True
    return not any(_is_within_root(real, root) for root in roots)


def validate_preview_path(
    candidate: str | Path,
    roots: Iterable[str | Path],
) -> Path | None:
    """Return a readable Markdown path inside *roots*, or ``None``.

    UNC / device paths, ``..`` traversal, non-Markdown suffixes, oversized
    files, and symlink escapes are refused before the file is opened.
    """
    raw = str(candidate)
    if is_rejected_raw_target(raw) or _has_dotdot(raw):
        return None
    allowed = [root for root in (_resolved_root(Path(item)) for item in roots) if root]
    if not allowed:
        return None
    try:
        path = Path(raw)
        if path.suffix.lower() not in MARKDOWN_EXTENSIONS:
            return None
        if not path.exists() or not path.is_file():
            return None
        if path.is_symlink() and _symlink_escapes(path, allowed):
            return None
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None
    if is_rejected_raw_target(str(resolved)) or _has_dotdot(str(resolved)):
        return None
    if resolved.suffix.lower() not in MARKDOWN_EXTENSIONS:
        return None
    if not any(_is_within_root(resolved, root) for root in allowed):
        return None
    try:
        size = resolved.stat().st_size
    except OSError:
        return None
    if size <= 0 or size > MAX_FILE_BYTES:
        return None
    return resolved


def _wiki_target_from_href(href: str) -> str | None:
    text = href.strip()
    match = _WIKI_HTTPS.match(text)
    if match:
        return unquote(match.group(1))
    if text.lower().startswith("wikilink:"):
        return unquote(text.split(":", 1)[1])
    return None


def _markdown_href_path(href: str, current_file: Path | None) -> Path | None:
    if current_file is None:
        return None
    try:
        parsed = urlsplit(href)
    except ValueError:
        return None
    if parsed.scheme or parsed.netloc:
        if parsed.scheme.lower() == "file" and not parsed.netloc:
            raw = unquote(parsed.path)
            if is_rejected_raw_target(raw) or _has_dotdot(raw):
                return None
            return Path(raw)
        return None
    relative = unquote(parsed.path)
    if not relative or relative.startswith("#"):
        return None
    if is_rejected_raw_target(relative) or _has_dotdot(relative):
        return None
    if Path(relative).suffix.lower() not in MARKDOWN_EXTENSIONS:
        return None
    return (current_file.parent / relative)


def resolve_preview_target(
    href: str,
    *,
    current_file: str | Path | None,
    vault_roots: Iterable[str | Path] | None = None,
    link_index: LinkIndex | None = None,
) -> tuple[Path, str] | None:
    """Map a preview href to ``(path, heading)`` after security checks."""
    if is_rejected_raw_target(href):
        return None
    current = Path(current_file) if current_file else None
    roots = allowed_preview_roots(current, vault_roots)
    heading = ""
    candidate: Path | None = None

    wiki = _wiki_target_from_href(href)
    if wiki is not None:
        if is_rejected_raw_target(wiki) or _has_dotdot(wiki):
            return None
        page, heading = split_wikilink_target(wiki)
        if not page:
            if current is None:
                return None
            candidate = current
        elif link_index is not None:
            resolved = link_index.resolve(wiki, current)
            candidate = Path(resolved) if resolved else None
        if candidate is None and current is not None:
            name = page.replace("\\", "/").rsplit("/", 1)[-1]
            if name.lower().endswith(".md"):
                name = name[:-3]
            if name and not _has_dotdot(name) and "/" not in name and "\\" not in name:
                for ext in (".md", ".markdown"):
                    guess = current.parent / f"{name}{ext}"
                    if guess.exists():
                        candidate = guess
                        break
    else:
        candidate = _markdown_href_path(href, current)
        try:
            heading = unquote(urlsplit(href).fragment)
        except ValueError:
            heading = ""

    if candidate is None:
        return None
    safe = validate_preview_path(candidate, roots)
    if safe is None:
        return None
    return safe, heading


def snippet_markdown(text: str, heading: str = "") -> str:
    """Return a bounded Markdown snippet, optionally starting at *heading*."""
    source = text.replace("\r\n", "\n").replace("\r", "\n")
    if heading:
        needle = heading.strip().casefold()
        lines = source.split("\n")
        start = 0
        for index, line in enumerate(lines):
            stripped = line.lstrip("#").strip().casefold()
            if line.startswith("#") and stripped == needle:
                start = index
                break
        source = "\n".join(lines[start:])
    snippet = source.strip()
    if len(snippet) > MAX_SNIPPET_CHARS:
        snippet = snippet[:MAX_SNIPPET_CHARS].rstrip() + "\n…"
    return snippet


class _PreviewSanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._out: list[str] = []
        self._drop = 0
        self._stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        name = tag.lower()
        if name in _DROP_TAGS:
            self._drop += 1
            return
        if self._drop or name not in _SAFE_TAGS:
            return
        allowed = _SAFE_ATTRS.get(name, frozenset())
        parts = [name]
        for key, value in attrs:
            attr = (key or "").lower()
            if attr.startswith("on") or attr in {"style", "src", "srcset"}:
                continue
            if attr not in allowed:
                continue
            raw = "" if value is None else str(value)
            if attr == "href":
                if is_rejected_raw_target(raw) or raw.strip().lower().startswith("javascript:"):
                    continue
            parts.append(f'{attr}="{_escape_attr(raw)}"')
        html = "<" + " ".join(parts) + ">"
        self._out.append(html)
        if name not in _VOID_TAGS:
            self._stack.append(name)

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if name in _DROP_TAGS:
            if self._drop:
                self._drop -= 1
            return
        if self._drop or name not in _SAFE_TAGS or name in _VOID_TAGS:
            return
        if name in self._stack:
            while self._stack:
                current = self._stack.pop()
                self._out.append(f"</{current}>")
                if current == name:
                    break

    def handle_data(self, data: str) -> None:
        if not self._drop:
            self._out.append(_escape_text(data))

    def handle_entityref(self, name: str) -> None:
        if not self._drop:
            self._out.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if not self._drop:
            self._out.append(f"&#{name};")

    def close(self) -> str:  # type: ignore[override]
        super().close()
        while self._stack:
            self._out.append(f"</{self._stack.pop()}>")
        html = "".join(self._out)
        if len(html) > MAX_HTML_CHARS:
            html = html[:MAX_HTML_CHARS]
        return html


def _escape_text(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _escape_attr(text: str) -> str:
    return _escape_text(text).replace('"', "&quot;")


def sanitize_preview_html(html: str) -> str:
    """Strip scripts, handlers, and unknown tags from rendered note HTML."""
    parser = _PreviewSanitizer()
    try:
        parser.feed(html or "")
        return parser.close()
    except Exception:  # noqa: BLE001 - fail closed on hostile markup
        return ""


def render_preview_fragment(markdown: str, heading: str = "") -> str:
    """Render a note snippet with the converter body pipeline, then sanitize."""
    snippet = snippet_markdown(markdown, heading)
    if not snippet:
        return ""
    rendered = render_body(snippet)
    return sanitize_preview_html(rendered.body)


def read_preview_markdown(path: Path) -> str | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if len(data) > MAX_FILE_BYTES:
        return None
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeError:
            return None
    try:
        return data.decode("utf-8")
    except UnicodeError:
        try:
            return data.decode("utf-8-sig")
        except UnicodeError:
            return None


def build_preview_payload(
    href: str,
    *,
    current_file: str | Path | None,
    vault_roots: Iterable[str | Path] | None = None,
    link_index: LinkIndex | None = None,
) -> dict[str, Any]:
    """Host reply for one hover request. Never raises to the page."""
    target = resolve_preview_target(
        href,
        current_file=current_file,
        vault_roots=vault_roots,
        link_index=link_index,
    )
    if target is None:
        return {"ok": False, "error": "unavailable"}
    path, heading = target
    text = read_preview_markdown(path)
    if text is None:
        return {"ok": False, "error": "unreadable"}
    html = render_preview_fragment(text, heading)
    if not html:
        return {"ok": False, "error": "empty"}
    return {
        "ok": True,
        "title": path.stem,
        "html": html,
    }


def preview_payload_json(href: str, **kwargs: Any) -> str:
    return json.dumps(build_preview_payload(href, **kwargs), ensure_ascii=False)


def install_on_window(window) -> None:
    """Register the hover-preview host handler on the main renderer bridge."""

    def handler(href: str) -> dict[str, Any]:
        current = getattr(window, "_current_file", None)
        roots: list[Path] = []
        search = getattr(window, "_search_roots", None)
        if callable(search):
            try:
                roots = list(search() or [])
            except Exception:  # noqa: BLE001
                roots = []
        return build_preview_payload(
            href if isinstance(href, str) else "",
            current_file=current,
            vault_roots=roots,
            link_index=getattr(window, "_link_index", None),
        )

    renderer = getattr(window, "_renderer", None)
    bridge = getattr(renderer, "bridge", None)
    setter = getattr(bridge, "set_link_preview_handler", None)
    if callable(setter):
        setter(handler)
