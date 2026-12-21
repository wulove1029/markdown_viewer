"""Bidirectional Tangram ↔ Markdown Viewer link helpers.

Qt-free. Tangram article URLs are accepted only when the scheme is ``http``
or ``https``. ``javascript:``, ``file:``, and UNC / protocol-relative targets
are rejected. Front matter updates go through
:class:`app.frontmatter_properties.PropertiesDocument` so the Markdown body
bytes stay unchanged.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote, unquote, urlparse, urlunparse

from .frontmatter_properties import PropertiesDocument
from .url_protocol import SCHEME as MARKDOWNVIEWER_SCHEME

TANGRAM_BASE_URL_KEY = "tangram_base_url"
TANGRAM_ID_KEY = "tangram_id"
TANGRAM_URL_KEY = "tangram_url"
DEFAULT_TANGRAM_BASE_URL = ""
OPEN_MODES = frozenset({"preview", "source"})

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_SAFE_ID = re.compile(r"^[A-Za-z0-9._~-]+$")
_BLOCKED_SCHEMES = frozenset({
    "javascript", "file", "data", "vbscript", "about", "blob",
})


def is_safe_http_url(url: str) -> bool:
    """True when *url* is an ``http`` / ``https`` URL with a host."""
    if not isinstance(url, str):
        return False
    text = url.strip()
    if not text or _CONTROL.search(text):
        return False
    if text.startswith(("\\\\", "//")):
        return False
    parsed = urlparse(text)
    scheme = parsed.scheme.lower()
    if scheme in _BLOCKED_SCHEMES or scheme not in {"http", "https"}:
        return False
    if not parsed.netloc or parsed.netloc.startswith(("\\", "/")):
        return False
    if "\\" in parsed.netloc or _CONTROL.search(parsed.netloc):
        return False
    return True


def normalize_tangram_base_url(url: str | None) -> str | None:
    """Return a stored base URL, ``""`` when unset, or ``None`` if invalid."""
    if url is None:
        return DEFAULT_TANGRAM_BASE_URL
    if not isinstance(url, str):
        return None
    text = url.strip()
    if not text:
        return DEFAULT_TANGRAM_BASE_URL
    if not is_safe_http_url(text):
        return None
    parsed = urlparse(text)
    cleaned = urlunparse((
        parsed.scheme.lower(),
        parsed.netloc,
        parsed.path.rstrip("/"),
        "",
        "",
        "",
    ))
    return cleaned


def _heading_fragment(heading: str | None) -> str:
    if heading is None:
        return ""
    text = str(heading).strip()
    if not text or _CONTROL.search(text):
        return ""
    if text.startswith("#"):
        text = text[1:].strip()
    return quote(text, safe="")


def build_tangram_article_url(
    *,
    tangram_url: str | None = None,
    tangram_id: str | None = None,
    base_url: str | None = None,
    heading: str | None = None,
) -> str | None:
    """Build a Tangram article URL from ``tangram_url`` or ``tangram_id``.

    ``tangram_url`` wins when it is a safe http(s) URL. Otherwise *tangram_id*
    is joined to the configured *base_url*. An optional *heading* becomes the
    URL fragment.
    """
    fragment = _heading_fragment(heading)
    candidate = (tangram_url or "").strip()
    if candidate:
        parsed = urlparse(candidate)
        rebuilt = urlunparse((
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            parsed.query,
            "",
        ))
        if not is_safe_http_url(rebuilt):
            return None
        if fragment:
            return rebuilt + "#" + fragment
        if parsed.fragment and not _CONTROL.search(parsed.fragment):
            return rebuilt + "#" + quote(unquote(parsed.fragment), safe="")
        return rebuilt

    identity = (tangram_id or "").strip()
    base = normalize_tangram_base_url(base_url)
    if not identity or not base or not _SAFE_ID.fullmatch(identity):
        return None
    url = f"{base}/{quote(identity, safe='-._~')}"
    if fragment:
        return url + "#" + fragment
    return url


def parse_tangram_article_url(url: str) -> dict[str, str] | None:
    """Parse a Tangram article URL into ``url``, ``heading``, and ``tangram_id``."""
    if not isinstance(url, str) or not url.strip():
        return None
    text = url.strip()
    parsed = urlparse(text)
    without_fragment = urlunparse((
        parsed.scheme,
        parsed.netloc,
        parsed.path,
        parsed.params,
        parsed.query,
        "",
    ))
    if not is_safe_http_url(without_fragment):
        return None
    heading = unquote(parsed.fragment).strip() if parsed.fragment else ""
    if heading and _CONTROL.search(heading):
        heading = ""
    identity = ""
    segment = parsed.path.rstrip("/").rsplit("/", 1)[-1] if parsed.path else ""
    if segment and _SAFE_ID.fullmatch(unquote(segment)):
        identity = unquote(segment)
    result = {"url": without_fragment, "heading": heading, "tangram_id": identity}
    return result


def read_tangram_properties(raw: bytes) -> dict[str, str]:
    """Read ``tangram_id`` / ``tangram_url`` from Markdown front matter."""
    document = PropertiesDocument.parse(raw)
    values = document.values if isinstance(document.values, dict) else {}
    result: dict[str, str] = {}
    for key in (TANGRAM_ID_KEY, TANGRAM_URL_KEY):
        value: Any = values.get(key)
        if value is None or isinstance(value, (dict, list)):
            continue
        text = str(value).strip()
        if text:
            result[key] = text
    return result


def update_tangram_properties(
    raw: bytes,
    *,
    tangram_id: str | None = None,
    tangram_url: str | None = None,
) -> bytes:
    """Write Tangram front matter keys and keep the Markdown body bytes."""
    updates: dict[str, str] = {}
    if tangram_id is not None:
        identity = str(tangram_id).strip()
        if identity and not _SAFE_ID.fullmatch(identity):
            raise ValueError("tangram_id 含有不允許的字元。")
        updates[TANGRAM_ID_KEY] = identity
    if tangram_url is not None:
        text = str(tangram_url).strip()
        if text and not is_safe_http_url(text):
            raise ValueError("tangram_url 只接受 http 或 https。")
        updates[TANGRAM_URL_KEY] = text
    if not updates:
        return raw
    return PropertiesDocument.parse(raw).update(updates)


def tangram_url_for_document(
    raw: bytes,
    base_url: str = DEFAULT_TANGRAM_BASE_URL,
    heading: str | None = None,
) -> str | None:
    """Resolve the Tangram URL for a Markdown document's front matter."""
    props = read_tangram_properties(raw)
    return build_tangram_article_url(
        tangram_url=props.get(TANGRAM_URL_KEY),
        tangram_id=props.get(TANGRAM_ID_KEY),
        base_url=base_url,
        heading=heading,
    )


def build_markdownviewer_open_url(
    path: str,
    *,
    heading: str | None = None,
    line: int | None = None,
    mode: str | None = None,
) -> str:
    """Build ``markdownviewer://open?path=...`` with optional heading/line/mode."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError("path is required")
    parts = ["path=" + quote(path, safe="")]
    if heading is not None and str(heading).strip():
        parts.append("heading=" + quote(str(heading).strip(), safe=""))
    if line is not None:
        number = int(line)
        if number < 1:
            raise ValueError("line must be >= 1")
        parts.append(f"line={number}")
    if mode is not None and str(mode).strip():
        normalized = str(mode).strip().lower()
        if normalized not in OPEN_MODES:
            raise ValueError("mode must be preview or source")
        parts.append("mode=" + normalized)
    return f"{MARKDOWNVIEWER_SCHEME}://open?" + "&".join(parts)
