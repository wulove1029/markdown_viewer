"""Hardened image loading for PPTX / DOCX export.

Qt-free, standard-library only. Remote ``http`` / ``https`` fetches validate
scheme, port, userinfo, hostname, and every DNS address before connecting;
redirect targets are re-checked. Local paths reject explicit UNC, device-
namespace, and ``file:`` sources before any filesystem access.

When no system proxy is configured the TCP connection is pinned to a
pre-validated address so a later DNS answer cannot rebind to a private
target. ``Host`` and TLS SNI still use the original hostname.

When a system proxy *is* configured the proxy performs the outbound
connection. This module still pre-validates the URL and every resolved
address, but it cannot pin the proxy's TCP peer or observe the address the
proxy actually dials. DNS rebinding between our lookup and the proxy's
lookup, or a proxy that connects by name, remains a residual risk.
"""

from __future__ import annotations

import http.client
import ipaddress
import logging
import socket
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urljoin, urlparse

from .web_security import is_network_path_link

log = logging.getLogger(__name__)

REMOTE_IMAGE_TIMEOUT_SECONDS = 5.0
REMOTE_IMAGE_EXPORT_DEADLINE_SECONDS = 30.0
REMOTE_IMAGE_MAX_TOTAL_BYTES = 8 * 1024 * 1024
REMOTE_IMAGE_MAX_IMAGE_BYTES = 8 * 1024 * 1024
REMOTE_IMAGE_MAX_REDIRECTS = 3

_ALLOWED_PORTS = {"http": 80, "https": 443}
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_READ_CHUNK = 64 * 1024
_NAT64_WELL_KNOWN = ipaddress.IPv6Network("64:ff9b::/96")
_URL_IGNORED = str.maketrans("", "", "\t\n\r")
_URL_LEADING = "".join(chr(code) for code in range(0x21))


class RemoteImageBudget:
    """Shared byte budget and monotonic deadline for one export run."""

    def __init__(
        self,
        max_bytes: int = REMOTE_IMAGE_MAX_TOTAL_BYTES,
        deadline_seconds: float = REMOTE_IMAGE_EXPORT_DEADLINE_SECONDS,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_image_bytes: int = REMOTE_IMAGE_MAX_IMAGE_BYTES,
    ) -> None:
        self.remaining = max_bytes
        self.max_image_bytes = max_image_bytes
        self._clock = clock
        self.deadline = clock() + deadline_seconds

    def remaining_time(self) -> float:
        return max(0.0, self.deadline - self._clock())

    def consume(self, size: int) -> bool:
        if size > self.remaining:
            self.remaining = 0
            return False
        self.remaining -= size
        return True


# Backward-compatible alias used by the Office exporters.
_RemoteImageBudget = RemoteImageBudget


def load_image_bytes(
    src: str,
    base_dir: Any,
    remote_budget: RemoteImageBudget | None = None,
) -> bytes | None:
    """Return bytes for *src* (local path or remote URL), or ``None``.

    Failures never raise: callers keep the existing placeholder fallback.
    """
    if not isinstance(src, str) or not src:
        return None
    if _looks_like_remote_url(src):
        budget = remote_budget or RemoteImageBudget()
        return _fetch_remote_image(src, budget)
    return _read_local_image(src, base_dir)


def is_blocked_local_image_src(src: str) -> bool:
    """True when *src* is an explicit UNC, device, or ``file:`` image source.

    Relative paths are not blocked here: a note that itself lives on a UNC
    share may still load images that stay beside that note via *base_dir*.
    """
    if is_network_path_link(src):
        return True
    value = unquote(src or "").translate(_URL_IGNORED).lstrip(_URL_LEADING)
    return value[:5].lower() == "file:"


def validate_remote_image_url(url: str) -> tuple[str, str, int] | None:
    """Return ``(scheme, hostname, port)`` when *url* is an allowed fetch target."""
    parsed_ok = _parse_allowed_url(url)
    if parsed_ok is None:
        return None
    scheme, hostname, port, _parsed = parsed_ok
    return scheme, hostname, port


def resolve_validated_addresses(hostname: str, port: int) -> list[str] | None:
    """Resolve *hostname* and return every address, or ``None`` if any is unsafe."""
    literal = _literal_ip(hostname)
    if literal is not None:
        if _ip_is_blocked(literal):
            return None
        return [str(literal)]
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError:
        return None
    addresses: list[str] = []
    seen: set[str] = set()
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            return None
        ip_text = sockaddr[0]
        try:
            ip = ipaddress.ip_address(ip_text)
        except ValueError:
            return None
        if _ip_is_blocked(ip):
            return None
        text = str(ip)
        if text not in seen:
            seen.add(text)
            addresses.append(text)
    return addresses or None


def _looks_like_remote_url(src: str) -> bool:
    stripped = src.lstrip()
    lowered = stripped[:8].lower()
    return lowered.startswith("http://") or lowered.startswith("https://") or "://" in stripped


def _read_local_image(src: str, base_dir: Any) -> bytes | None:
    if is_blocked_local_image_src(src):
        _log_failure("", "", "unc_or_file_path")
        return None
    path = Path(src)
    if not path.is_absolute() and base_dir is not None:
        path = Path(base_dir) / src
    try:
        return path.read_bytes()
    except Exception:
        return None


def _fetch_remote_image(src: str, budget: RemoteImageBudget) -> bytes | None:
    timeout_cap = min(REMOTE_IMAGE_TIMEOUT_SECONDS, budget.remaining_time())
    if timeout_cap <= 0:
        _log_url_failure(src, "export_deadline")
        return None
    image_deadline = time.monotonic() + timeout_cap
    current = src
    hops = 0
    while True:
        remaining = min(budget.remaining_time(), image_deadline - time.monotonic())
        if remaining <= 0:
            _log_url_failure(current, "timeout")
            return None
        parsed_ok = _parse_allowed_url(current)
        if parsed_ok is None:
            _log_url_failure(current, "url_rejected")
            return None
        scheme, hostname, port, parsed = parsed_ok
        addresses = resolve_validated_addresses(hostname, port)
        if not addresses:
            _log_failure(scheme, hostname, "dns_or_ip_rejected")
            return None
        proxy_url = _proxy_url_for(parsed)
        try:
            status, headers, body, closer = _request_once(
                current,
                parsed,
                addresses[0],
                remaining,
                proxy_url,
            )
        except TimeoutError:
            _log_failure(scheme, hostname, "timeout")
            return None
        except Exception:
            _log_failure(scheme, hostname, "fetch_failed")
            return None
        try:
            if status in _REDIRECT_STATUSES:
                hops += 1
                if hops > REMOTE_IMAGE_MAX_REDIRECTS:
                    _log_failure(scheme, hostname, "redirect_limit")
                    return None
                location = headers.get("Location") or headers.get("location")
                if not location:
                    _log_failure(scheme, hostname, "redirect_missing_location")
                    return None
                current = urljoin(current, location)
                continue
            if status != 200:
                _log_failure(scheme, hostname, f"http_status_{status}")
                return None
            data = _read_body(body, headers, budget, image_deadline)
            if data is None:
                _log_failure(scheme, hostname, "budget_or_timeout")
            return data
        finally:
            closer()


def _parse_allowed_url(url: str) -> tuple[str, str, int, Any] | None:
    try:
        parsed = urlparse(url)
    except Exception:
        return None
    scheme = (parsed.scheme or "").lower()
    if scheme not in _ALLOWED_PORTS:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    hostname = parsed.hostname
    if not hostname:
        return None
    hostname = hostname.rstrip(".")
    if _hostname_is_blocked(hostname):
        return None
    default_port = _ALLOWED_PORTS[scheme]
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is None:
        port = default_port
    elif port != default_port:
        return None
    return scheme, hostname, port, parsed


def _hostname_is_blocked(hostname: str) -> bool:
    host = hostname.casefold()
    return host == "localhost" or host.endswith(".localhost") or host.endswith(".local")


def _literal_ip(hostname: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(hostname)
    except ValueError:
        pass
    if hostname.isdigit():
        value = int(hostname)
        if 0 <= value <= 0xFFFFFFFF:
            return ipaddress.IPv4Address(value)
    try:
        packed = socket.inet_aton(hostname)
    except OSError:
        return None
    return ipaddress.IPv4Address(packed)


def _unwrap_ips(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    found: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [ip]
    if not isinstance(ip, ipaddress.IPv6Address):
        return found
    if ip.ipv4_mapped is not None:
        found.append(ip.ipv4_mapped)
    if ip.sixtofour is not None:
        found.append(ip.sixtofour)
    if ip.teredo is not None:
        found.extend(ip.teredo)
    if ip in _NAT64_WELL_KNOWN:
        found.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return found


def _single_ip_blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )


def _ip_is_blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip in _NAT64_WELL_KNOWN:
        # Well-known NAT64 can embed a public IPv4 while remaining a
        # translator prefix; refuse the whole 64:ff9b::/96 range.
        return True
    candidates = _unwrap_ips(ip)
    outer_tunneled = len(candidates) > 1
    if outer_tunneled:
        # Mapped / 6to4 / Teredo wrappers are often flagged reserved or
        # private even when the embedded IPv4 is public; judge the inner
        # address, but still refuse a multicast / loopback outer form.
        if ip.is_multicast or ip.is_unspecified or ip.is_loopback or ip.is_link_local:
            return True
        return any(_single_ip_blocked(candidate) for candidate in candidates[1:])
    return _single_ip_blocked(ip)


def _proxy_url_for(parsed: Any) -> str | None:
    """Return the proxy URL for *parsed*, or ``None`` when connecting direct.

    Residual risk is documented on the module: a proxy dials on our behalf.
    """
    hostname = parsed.hostname or ""
    try:
        if urllib.request.proxy_bypass(hostname):
            return None
    except Exception:
        pass
    proxies = urllib.request.getproxies()
    scheme = (parsed.scheme or "").lower()
    return proxies.get(scheme) or None


def _request_once(
    url: str,
    parsed: Any,
    pinned_ip: str,
    timeout: float,
    proxy_url: str | None,
) -> tuple[int, Any, Any, Callable[[], None]]:
    if proxy_url:
        return _request_via_proxy(url, timeout, proxy_url)
    return _request_pinned(parsed, pinned_ip, timeout)


def _request_pinned(
    parsed: Any,
    pinned_ip: str,
    timeout: float,
) -> tuple[int, Any, Any, Callable[[], None]]:
    hostname = parsed.hostname or ""
    port = parsed.port or _ALLOWED_PORTS[parsed.scheme.lower()]
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    headers = {
        "Host": _host_header(parsed),
        "User-Agent": "MarkdownViewer-export",
        "Accept": "image/*,*/*;q=0.8",
        "Connection": "close",
    }
    if parsed.scheme.lower() == "https":
        context = ssl.create_default_context()
        conn: http.client.HTTPConnection = _PinnedHTTPSConnection(
            hostname, port, pinned_ip, timeout, context
        )
    else:
        conn = _PinnedHTTPConnection(hostname, port, pinned_ip, timeout)
    conn.request("GET", path, headers=headers)
    response = conn.getresponse()

    def closer() -> None:
        try:
            response.close()
        finally:
            conn.close()

    return response.status, response.headers, response, closer


def _request_via_proxy(
    url: str,
    timeout: float,
    proxy_url: str,
) -> tuple[int, Any, Any, Callable[[], None]]:
    handler = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
    opener = urllib.request.build_opener(handler, _NoRedirectHandler)
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "MarkdownViewer-export",
            "Accept": "image/*,*/*;q=0.8",
        },
        method="GET",
    )
    try:
        response = opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        response = exc

    def closer() -> None:
        response.close()

    return int(response.status), response.headers, response, closer


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, pinned_ip: str, timeout: float) -> None:
        super().__init__(host, port, timeout=timeout)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:
        self.sock = socket.create_connection((self._pinned_ip, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(
        self,
        host: str,
        port: int,
        pinned_ip: str,
        timeout: float,
        context: ssl.SSLContext,
    ) -> None:
        super().__init__(host, port, timeout=timeout, context=context)
        self._pinned_ip = pinned_ip
        self._ssl_context = context

    def connect(self) -> None:
        sock = socket.create_connection((self._pinned_ip, self.port), self.timeout)
        self.sock = self._ssl_context.wrap_socket(sock, server_hostname=self.host)


def _host_header(parsed: Any) -> str:
    hostname = parsed.hostname or ""
    if ":" in hostname:
        return f"[{hostname}]"
    return hostname


def _read_body(
    body: Any,
    headers: Any,
    budget: RemoteImageBudget,
    image_deadline: float,
) -> bytes | None:
    content_length = headers.get("Content-Length") if headers is not None else None
    if content_length:
        try:
            length = int(content_length)
        except (TypeError, ValueError):
            length = -1
        if length > budget.max_image_bytes or length > budget.remaining:
            return None
    chunks: list[bytes] = []
    image_total = 0
    while True:
        if time.monotonic() >= image_deadline or budget.remaining_time() <= 0:
            return None
        chunk = body.read(_READ_CHUNK)
        if not chunk:
            break
        image_total += len(chunk)
        if image_total > budget.max_image_bytes:
            return None
        if not budget.consume(len(chunk)):
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _log_url_failure(url: str, reason: str) -> None:
    scheme = ""
    host = ""
    try:
        parsed = urlparse(url)
        scheme = parsed.scheme or ""
        host = parsed.hostname or ""
    except Exception:
        pass
    _log_failure(scheme, host, reason)


def _log_failure(scheme: str, host: str, reason: str) -> None:
    log.warning(
        "export image fetch failed: scheme=%s host=%s reason=%s",
        scheme,
        host,
        reason,
    )
