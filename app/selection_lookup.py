"""Open a text selection in a dictionary, Wikipedia, or web search.

Every URL is built here and rejected unless it is a plain ``https://`` URL
with no control characters. Callers open the result with
``QDesktopServices.openUrl`` (or an injected opener in tests).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

# Long selections become multi-kilobyte URLs. Cap the query before encoding.
MAX_QUERY_CHARS = 200

_CONTROLS = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class LookupTarget:
    kind: str
    label: str
    template: str


LOOKUP_TARGETS: tuple[LookupTarget, ...] = (
    LookupTarget(
        "dictionary",
        "查字典",
        "https://dict.revised.moe.edu.tw/search.jsp?word={query}",
    ),
    LookupTarget(
        "wikipedia",
        "維基百科",
        "https://zh.wikipedia.org/w/index.php?search={query}",
    ),
    LookupTarget(
        "web",
        "外部搜尋",
        "https://www.google.com/search?hl=zh-TW&q={query}",
    ),
)


def normalize_lookup_text(text: str) -> str:
    """Collapse whitespace and drop control characters. Empty means do nothing."""
    if not text:
        return ""
    cleaned = _CONTROLS.sub(" ", str(text))
    cleaned = " ".join(cleaned.split())
    return cleaned[:MAX_QUERY_CHARS]


def is_safe_https_url(url: str) -> bool:
    """True only for a literal ``https://`` URL with a host and no controls.

    ``http://``, ``javascript:``, ``file:``, credentials, backslashes, and any
    ASCII control character are rejected. The scheme check is case-sensitive
    on the raw string so ``HTTPS://`` is not treated as equivalent.
    """
    if not isinstance(url, str) or not url.startswith("https://"):
        return False
    if _CONTROLS.search(url):
        return False
    if any(char in url for char in " \t\\"):
        return False
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return False
    if parts.username is not None or parts.password is not None:
        return False
    return True


def build_lookup_url(kind: str, text: str) -> str | None:
    """Return an encoded ``https://`` URL, or ``None`` when there is nothing to look up."""
    query = normalize_lookup_text(text)
    if not query:
        return None
    target = next((item for item in LOOKUP_TARGETS if item.kind == kind), None)
    if target is None:
        return None
    encoded = quote(query, safe="", encoding="utf-8", errors="strict")
    url = target.template.format(query=encoded)
    if not is_safe_https_url(url):
        return None
    return url


def open_lookup_url(url: str, opener: Callable[[str], object] | None = None) -> bool:
    """Open *url* after :func:`is_safe_https_url`. Never opens any other scheme."""
    if not is_safe_https_url(url):
        return False
    if opener is None:
        opener = _desktop_opener
    return bool(opener(url))


def _desktop_opener(url: str) -> bool:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    return bool(QDesktopServices.openUrl(QUrl(url)))


def append_lookup_actions(menu, text: str, opener: Callable[[str], object] | None = None):
    """Add dictionary / Wikipedia / web actions after the caller’s translate item.

    Whitespace-only selections add nothing. Each action opens the URL that was
    validated when the menu was built.
    """
    actions = []
    for target in LOOKUP_TARGETS:
        url = build_lookup_url(target.kind, text)
        if url is None:
            continue
        action = menu.addAction(target.label)
        action.setData(url)
        action.triggered.connect(
            lambda _checked=False, safe_url=url, open_url=opener: open_lookup_url(
                safe_url, open_url
            )
        )
        actions.append(action)
    return actions
