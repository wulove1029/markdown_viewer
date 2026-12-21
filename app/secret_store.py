"""Encrypt the DeepL API key at rest with Windows DPAPI.

The key is stored in QSettings under ``translate_deepl_key``.  On Windows the
value is ``dpapi:v1:<base64>`` produced by ``CryptProtectData``; existing
plaintext values are rewritten on the next successful load.  Other platforms
keep plaintext and emit a one-time warning.  Log messages never include the
secret or the ciphertext.
"""

from __future__ import annotations

import base64
import binascii
import logging
import sys
from typing import Any

from PySide6.QtCore import QSettings

from .translate import DEEPL_KEY

log = logging.getLogger(__name__)

STORAGE_PREFIX = "dpapi:v1:"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1
_warned_plaintext_fallback = False


def _is_windows() -> bool:
    return sys.platform == "win32"


def _stored_text(settings: QSettings, key: str) -> str:
    raw: Any = settings.value(key, "")
    if raw is None:
        return ""
    return str(raw)


def _warn_plaintext_fallback() -> None:
    global _warned_plaintext_fallback
    if _warned_plaintext_fallback:
        return
    _warned_plaintext_fallback = True
    log.warning(
        "DeepL API key is stored in plaintext because DPAPI is unavailable on this platform"
    )


def _protect_bytes(data: bytes) -> bytes:
    """Encrypt *data* with CryptProtectData.  Windows only."""
    if sys.platform != "win32":
        raise OSError("DPAPI is only available on Windows")

    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_byte)),
        ]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(DATA_BLOB),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL

    buffer = ctypes.create_string_buffer(data, len(data))
    blob_in = DATA_BLOB(
        len(data),
        ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)),
    )
    blob_out = DATA_BLOB()
    try:
        ok = crypt32.CryptProtectData(
            ctypes.byref(blob_in),
            None,
            None,
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(blob_out),
        )
        if not ok:
            raise OSError(ctypes.get_last_error(), "CryptProtectData failed")
        if not blob_out.pbData or blob_out.cbData <= 0:
            raise OSError("CryptProtectData returned an empty buffer")
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        if blob_out.pbData:
            kernel32.LocalFree(blob_out.pbData)


def _unprotect_bytes(data: bytes) -> bytes:
    """Decrypt *data* with CryptUnprotectData.  Windows only."""
    if sys.platform != "win32":
        raise OSError("DPAPI is only available on Windows")

    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_byte)),
        ]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL

    buffer = ctypes.create_string_buffer(data, len(data))
    blob_in = DATA_BLOB(
        len(data),
        ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)),
    )
    blob_out = DATA_BLOB()
    descr = wintypes.LPWSTR()
    try:
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(blob_in),
            ctypes.byref(descr),
            None,
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(blob_out),
        )
        if not ok:
            raise OSError(ctypes.get_last_error(), "CryptUnprotectData failed")
        if not blob_out.pbData:
            raise OSError("CryptUnprotectData returned an empty buffer")
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        if blob_out.pbData:
            kernel32.LocalFree(blob_out.pbData)
        if descr:
            kernel32.LocalFree(descr)


def _encrypt_for_storage(plaintext: str) -> str:
    protected = _protect_bytes(plaintext.encode("utf-8"))
    return STORAGE_PREFIX + base64.b64encode(protected).decode("ascii")


def _decrypt_from_storage(stored: str) -> str:
    payload = stored[len(STORAGE_PREFIX) :]
    protected = base64.b64decode(payload, validate=True)
    return _unprotect_bytes(protected).decode("utf-8")


def load_deepl_key(settings: QSettings, key: str = DEEPL_KEY) -> str:
    """Return the DeepL API key, migrating legacy plaintext on Windows."""
    stored = _stored_text(settings, key)
    if stored == "":
        return ""

    if stored.startswith(STORAGE_PREFIX):
        if not _is_windows():
            log.warning(
                "DeepL API key is DPAPI-protected and cannot be read on this platform"
            )
            return ""
        try:
            return _decrypt_from_storage(stored)
        except (OSError, ValueError, UnicodeDecodeError, binascii.Error):
            log.warning("Failed to decrypt the stored DeepL API key")
            return ""

    if _is_windows():
        try:
            settings.setValue(key, _encrypt_for_storage(stored))
            settings.sync()
        except OSError:
            log.warning("Failed to migrate the stored DeepL API key to DPAPI")
        return stored

    return stored


def save_deepl_key(settings: QSettings, value: str, key: str = DEEPL_KEY) -> None:
    """Persist the DeepL API key, encrypting it with DPAPI on Windows."""
    trimmed = (value or "").strip()
    if not trimmed:
        settings.remove(key)
        return

    if _is_windows():
        settings.setValue(key, _encrypt_for_storage(trimmed))
        return

    settings.setValue(key, trimmed)
    _warn_plaintext_fallback()
