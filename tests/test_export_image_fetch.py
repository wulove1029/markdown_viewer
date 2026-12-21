"""SSRF, redirect, budget, and UNC checks for Office export image loading."""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

from app import export_image_fetch
from app.export_image_fetch import (
    REMOTE_IMAGE_MAX_IMAGE_BYTES,
    REMOTE_IMAGE_MAX_REDIRECTS,
    REMOTE_IMAGE_MAX_TOTAL_BYTES,
    REMOTE_IMAGE_TIMEOUT_SECONDS,
    RemoteImageBudget,
    is_blocked_local_image_src,
    load_image_bytes,
    resolve_validated_addresses,
    validate_remote_image_url,
)
from app.pptx_export import _load_image_bytes

PUBLIC_IP = "8.8.8.8"


class FakeHeaders(dict):
    def get(self, key, default=None):
        return super().get(key, default)


class FakeBody:
    def __init__(self, payload: bytes):
        self._payload = payload
        self._offset = 0
        self.reads = 0

    def read(self, size: int) -> bytes:
        self.reads += 1
        chunk = self._payload[self._offset : self._offset + size]
        self._offset += len(chunk)
        return chunk


@pytest.fixture(autouse=True)
def _no_system_proxy(monkeypatch):
    monkeypatch.setattr(export_image_fetch, "_proxy_url_for", lambda _parsed: None)


def _public_addrinfo(host, port, type=0, *args, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, port))]


def _install_fetch(monkeypatch, handler, addrinfo=_public_addrinfo):
    monkeypatch.setattr(export_image_fetch.socket, "getaddrinfo", addrinfo)
    monkeypatch.setattr(export_image_fetch, "_request_once", handler)


def _ok_handler(payload: bytes, status: int = 200, headers: dict | None = None):
    def handler(url, parsed, pinned_ip, timeout, proxy_url):
        body = FakeBody(payload)
        hdrs = FakeHeaders(headers or {"Content-Length": str(len(payload))})
        return status, hdrs, body, lambda: None

    return handler


# --- URL policy -----------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.test/a.png",
        "file:///tmp/a.png",
        "gopher://example.test/a.png",
        "http://example.test:8080/a.png",
        "https://example.test:444/a.png",
        "http://example.test:443/a.png",
        "https://example.test:80/a.png",
        "https://user:pass@example.test/a.png",
        "https://user@example.test/a.png",
        "http://localhost/a.png",
        "http://foo.localhost/a.png",
        "http://printer.local/a.png",
        "http://LOCALHOST/a.png",
    ],
)
def test_validate_remote_image_url_rejects_disallowed_targets(url):
    assert validate_remote_image_url(url) is None
    assert load_image_bytes(url, None) is None


@pytest.mark.parametrize(
    "url, expected",
    [
        ("http://example.test/a.png", ("http", "example.test", 80)),
        ("https://example.test/a.png", ("https", "example.test", 443)),
        ("http://example.test:80/a.png", ("http", "example.test", 80)),
        ("https://example.test:443/a.png", ("https", "example.test", 443)),
        ("HTTPS://Example.TEST/a.png", ("https", "example.test", 443)),
    ],
)
def test_validate_remote_image_url_allows_standard_http(url, expected):
    assert validate_remote_image_url(url) == expected


# --- IP / DNS -------------------------------------------------------------


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "127.1",
        "2130706433",
        "10.0.0.8",
        "192.168.1.9",
        "172.16.0.4",
        "169.254.1.1",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "255.255.255.255",
        "[::1]",
        "[::ffff:127.0.0.1]",
        "[64:ff9b::7f00:1]",
        "[64:ff9b::808:808]",
        "[2002:7f00:1::]",
    ],
)
def test_blocked_literal_addresses_never_fetch(host, monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("blocked addresses must not open a connection")

    monkeypatch.setattr(export_image_fetch, "_request_once", boom)
    scheme_host = host if host.startswith("[") else host
    assert load_image_bytes(f"http://{scheme_host}/secret.png?token=abc", None) is None


def test_resolve_rejects_any_private_address_in_mixed_dns(monkeypatch):
    def mixed(host, port, type=0, *args, **kwargs):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, port)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port)),
        ]

    monkeypatch.setattr(export_image_fetch.socket, "getaddrinfo", mixed)
    assert resolve_validated_addresses("cdn.example.test", 443) is None


def test_resolve_uses_sock_stream_and_accepts_public_answers(monkeypatch):
    seen = {}

    def capture(host, port, type=0, *args, **kwargs):
        seen["type"] = type
        seen["host"] = host
        return _public_addrinfo(host, port, type=type)

    monkeypatch.setattr(export_image_fetch.socket, "getaddrinfo", capture)
    assert resolve_validated_addresses("cdn.example.test", 443) == [PUBLIC_IP]
    assert seen["type"] == socket.SOCK_STREAM
    assert seen["host"] == "cdn.example.test"


def test_ipv4_mapped_public_address_is_allowed():
    ip = export_image_fetch._literal_ip("::ffff:8.8.8.8")
    assert ip is not None
    assert export_image_fetch._ip_is_blocked(ip) is False


def test_teredo_with_documentation_client_is_blocked():
    ip = export_image_fetch._literal_ip("2001:0000:4136:e378:8000:63bf:3fff:fdd2")
    assert ip is not None
    assert export_image_fetch._ip_is_blocked(ip) is True


# --- fetch, pin, redirects, budgets --------------------------------------


def test_successful_fetch_returns_bytes_and_pins_validated_ip(monkeypatch):
    calls = []

    def handler(url, parsed, pinned_ip, timeout, proxy_url):
        calls.append((url, pinned_ip, timeout, proxy_url))
        payload = b"PNGDATA"
        return 200, FakeHeaders({"Content-Length": "7"}), FakeBody(payload), lambda: None

    _install_fetch(monkeypatch, handler)
    assert load_image_bytes("https://cdn.example.test/pic.png", None) == b"PNGDATA"
    assert calls[0][1] == PUBLIC_IP
    assert calls[0][2] <= REMOTE_IMAGE_TIMEOUT_SECONDS
    assert calls[0][3] is None


def test_pinned_http_connects_to_validated_ip_not_hostname(monkeypatch):
    connected = []

    def fake_getaddrinfo(host, port, type=0, *args, **kwargs):
        return _public_addrinfo(host, port, type=type)

    def fake_create_connection(address, timeout=None, *args, **kwargs):
        connected.append(address)
        raise OSError("stop after pin check")

    monkeypatch.setattr(export_image_fetch.socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(export_image_fetch.socket, "create_connection", fake_create_connection)
    assert load_image_bytes("http://cdn.example.test/pic.png", None) is None
    assert connected == [(PUBLIC_IP, 80)]


def test_redirect_target_is_revalidated(monkeypatch):
    hops = []

    def handler(url, parsed, pinned_ip, timeout, proxy_url):
        hops.append(url)
        if url.endswith("/start"):
            headers = FakeHeaders({"Location": "http://127.0.0.1/private.png"})
            return 302, headers, FakeBody(b""), lambda: None
        raise AssertionError("redirect to loopback must not be fetched")

    _install_fetch(monkeypatch, handler)
    assert load_image_bytes("http://cdn.example.test/start", None) is None
    assert hops == ["http://cdn.example.test/start"]


def test_redirect_to_file_or_ftp_is_blocked(monkeypatch):
    def handler(url, parsed, pinned_ip, timeout, proxy_url):
        headers = FakeHeaders({"Location": "file:///etc/passwd"})
        return 302, headers, FakeBody(b""), lambda: None

    _install_fetch(monkeypatch, handler)
    assert load_image_bytes("https://cdn.example.test/start", None) is None

    def ftp_handler(url, parsed, pinned_ip, timeout, proxy_url):
        headers = FakeHeaders({"Location": "ftp://cdn.example.test/x.png"})
        return 302, headers, FakeBody(b""), lambda: None

    _install_fetch(monkeypatch, ftp_handler)
    assert load_image_bytes("https://cdn.example.test/start", None) is None


def test_more_than_three_redirects_are_rejected(monkeypatch):
    hops = {"n": 0}

    def handler(url, parsed, pinned_ip, timeout, proxy_url):
        hops["n"] += 1
        headers = FakeHeaders({"Location": f"https://cdn.example.test/r{hops['n']}"})
        return 302, headers, FakeBody(b""), lambda: None

    _install_fetch(monkeypatch, handler)
    assert load_image_bytes("https://cdn.example.test/r0", None) is None
    assert hops["n"] == REMOTE_IMAGE_MAX_REDIRECTS + 1


def test_three_redirects_then_success(monkeypatch):
    hops = {"n": 0}

    def handler(url, parsed, pinned_ip, timeout, proxy_url):
        hops["n"] += 1
        if hops["n"] <= REMOTE_IMAGE_MAX_REDIRECTS:
            headers = FakeHeaders({"Location": f"https://cdn.example.test/r{hops['n']}"})
            return 302, headers, FakeBody(b""), lambda: None
        payload = b"OK"
        return 200, FakeHeaders({"Content-Length": "2"}), FakeBody(payload), lambda: None

    _install_fetch(monkeypatch, handler)
    assert load_image_bytes("https://cdn.example.test/r0", None) == b"OK"
    assert hops["n"] == REMOTE_IMAGE_MAX_REDIRECTS + 1


def test_timeout_error_returns_none(monkeypatch):
    def handler(url, parsed, pinned_ip, timeout, proxy_url):
        raise TimeoutError("slow")

    _install_fetch(monkeypatch, handler)
    assert load_image_bytes("https://cdn.example.test/slow.png", None) is None


def test_export_deadline_skips_fetch(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("expired export must not fetch")

    monkeypatch.setattr(export_image_fetch, "_request_once", boom)
    budget = RemoteImageBudget(deadline_seconds=0)
    assert load_image_bytes("https://cdn.example.test/a.png", None, budget) is None


def test_per_image_timeout_uses_remaining_deadline(monkeypatch):
    seen = {}

    def handler(url, parsed, pinned_ip, timeout, proxy_url):
        seen["timeout"] = timeout
        payload = b"x"
        return 200, FakeHeaders({"Content-Length": "1"}), FakeBody(payload), lambda: None

    _install_fetch(monkeypatch, handler)
    budget = RemoteImageBudget(deadline_seconds=1.5)
    assert load_image_bytes("https://cdn.example.test/a.png", None, budget) == b"x"
    assert 0 < seen["timeout"] <= 1.5
    assert seen["timeout"] < REMOTE_IMAGE_TIMEOUT_SECONDS


def test_per_image_and_total_byte_budgets(monkeypatch):
    def huge(url, parsed, pinned_ip, timeout, proxy_url):
        payload = b"a" * (REMOTE_IMAGE_MAX_IMAGE_BYTES + 1)
        return 200, FakeHeaders({}), FakeBody(payload), lambda: None

    _install_fetch(monkeypatch, huge)
    assert load_image_bytes("https://cdn.example.test/huge.png", None) is None

    budget = RemoteImageBudget(max_bytes=10)

    def first(url, parsed, pinned_ip, timeout, proxy_url):
        return 200, FakeHeaders({"Content-Length": "6"}), FakeBody(b"123456"), lambda: None

    _install_fetch(monkeypatch, first)
    assert load_image_bytes("https://cdn.example.test/a.png", None, budget) == b"123456"
    assert budget.remaining == 4

    def second(url, parsed, pinned_ip, timeout, proxy_url):
        body = FakeBody(b"12345")
        return 200, FakeHeaders({"Content-Length": "5"}), body, lambda: None

    _install_fetch(monkeypatch, second)
    assert load_image_bytes("https://cdn.example.test/b.png", None, budget) is None


def test_failure_logs_omit_query_strings(monkeypatch, caplog):
    def handler(url, parsed, pinned_ip, timeout, proxy_url):
        raise OSError("connect failed")

    _install_fetch(monkeypatch, handler)
    with caplog.at_level("WARNING", logger="app.export_image_fetch"):
        assert (
            load_image_bytes(
                "https://cdn.example.test/pic.png?token=supersecret",
                None,
            )
            is None
        )
    joined = " ".join(record.getMessage() for record in caplog.records)
    assert "supersecret" not in joined
    assert "token=" not in joined
    assert "scheme=https" in joined
    assert "host=cdn.example.test" in joined
    assert "reason=" in joined


def test_proxy_path_still_prevalidates_dns(monkeypatch):
    monkeypatch.setattr(
        export_image_fetch, "_proxy_url_for", lambda _parsed: "http://proxy.example:8080"
    )

    def private(host, port, type=0, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", port))]

    def boom(*_a, **_k):
        raise AssertionError("proxy fetch must not run for private DNS")

    monkeypatch.setattr(export_image_fetch.socket, "getaddrinfo", private)
    monkeypatch.setattr(export_image_fetch, "_request_once", boom)
    assert load_image_bytes("https://internal.example.test/a.png", None) is None


def test_proxy_fetch_is_used_after_prevalidation(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        export_image_fetch, "_proxy_url_for", lambda _parsed: "http://proxy.example:8080"
    )

    def handler(url, parsed, pinned_ip, timeout, proxy_url):
        seen["proxy"] = proxy_url
        seen["pinned"] = pinned_ip
        return 200, FakeHeaders({"Content-Length": "2"}), FakeBody(b"OK"), lambda: None

    _install_fetch(monkeypatch, handler)
    assert load_image_bytes("https://cdn.example.test/a.png", None) == b"OK"
    assert seen["proxy"] == "http://proxy.example:8080"
    assert seen["pinned"] == PUBLIC_IP


# --- local UNC / file URLs ------------------------------------------------


@pytest.mark.parametrize(
    "src",
    [
        r"\\attacker\share\x.png",
        "//attacker/share/x.png",
        r"\\.\UNC\attacker\share\x.png",
        r"\\?\UNC\attacker\share\x.png",
        "%5C%5Cattacker%5Cshare%5Cx.png",
        "file://attacker/share/x.png",
        "file:///C:/Windows/notepad.exe",
        "file:////./UNC/attacker/share/x.png",
        "//./UNC/attacker/share/x.png",
        "//?/UNC/attacker/share/x.png",
    ],
)
def test_explicit_unc_and_file_sources_are_rejected_before_filesystem(src, monkeypatch):
    touched = []

    def spy_read(self):
        touched.append(("read", str(self)))
        return b"nope"

    def spy_exists(self):
        touched.append(("exists", str(self)))
        return True

    monkeypatch.setattr(Path, "read_bytes", spy_read)
    monkeypatch.setattr(Path, "exists", spy_exists)
    assert is_blocked_local_image_src(src) is True
    assert load_image_bytes(src, r"\\server\share\notes") is None
    assert _load_image_bytes(src, r"\\server\share\notes") is None
    assert touched == []


def test_relative_image_beside_unc_note_still_loads(monkeypatch):
    reads = []

    def spy_read(self):
        reads.append(str(self).replace("\\", "/"))
        return b"PNGREL"

    monkeypatch.setattr(Path, "read_bytes", spy_read)
    base = r"\\server\share\notes"
    assert is_blocked_local_image_src("img/a.png") is False
    assert load_image_bytes("img/a.png", base) == b"PNGREL"
    assert reads
    assert reads[0].endswith("notes/img/a.png") or reads[0].endswith("notes\\img\\a.png")


def test_relative_local_image_still_loads(tmp_path):
    image = tmp_path / "local.png"
    image.write_bytes(b"LOCALPNG")
    assert load_image_bytes("local.png", tmp_path) == b"LOCALPNG"
    assert _load_image_bytes("local.png", tmp_path) == b"LOCALPNG"


def test_pptx_and_docx_relative_image_and_placeholder_regressions(tmp_path):
    pytest.importorskip("pptx")
    pytest.importorskip("docx")
    pymupdf = pytest.importorskip("pymupdf")
    from docx import Document
    from pptx import Presentation

    from app.docx_export import export_markdown_to_docx
    from app.pptx_export import export_markdown_to_pptx

    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 32, 20))
    pix.clear_with(120)
    png = tmp_path / "pic.png"
    pix.save(str(png))

    pptx_out = tmp_path / "ok.pptx"
    export_markdown_to_pptx("![pic](pic.png)\n", pptx_out, base_dir=tmp_path)
    pictures = [
        shape
        for slide in Presentation(str(pptx_out)).slides
        for shape in slide.shapes
        if shape.shape_type is not None and shape.shape_type == 13
    ]
    assert pictures

    pptx_missing = tmp_path / "missing.pptx"
    export_markdown_to_pptx("![gone](missing.png)\n", pptx_missing, base_dir=tmp_path)
    texts = []
    for slide in Presentation(str(pptx_missing)).slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                texts.append(shape.text_frame.text)
    assert any("gone" in text for text in texts)

    docx_out = tmp_path / "ok.docx"
    export_markdown_to_docx("![pic](pic.png)\n", docx_out, base_dir=tmp_path)
    assert len(Document(str(docx_out)).inline_shapes) == 1

    docx_unc = tmp_path / "unc.docx"
    export_markdown_to_docx("![unc](//attacker/share/x.png)\n", docx_unc, base_dir=tmp_path)
    unc_doc = Document(str(docx_unc))
    assert len(unc_doc.inline_shapes) == 0
    assert "[Image: unc]" in "\n".join(p.text for p in unc_doc.paragraphs)

    docx_missing = tmp_path / "missing.docx"
    export_markdown_to_docx("![missing alt](missing.png)\n", docx_missing, base_dir=tmp_path)
    assert "[Image: missing alt]" in "\n".join(
        p.text for p in Document(str(docx_missing)).paragraphs
    )


def test_total_budget_constant_matches_legacy_export_limit():
    assert REMOTE_IMAGE_MAX_TOTAL_BYTES == 8 * 1024 * 1024
