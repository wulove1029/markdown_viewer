"""Write replies and edits back into a PDF's own annotations.

Everywhere else in this feature the PDF is read-only. This module is the one
exception, and it is deliberately narrow:

* only **incremental** saves — the original bytes are never rewritten, so a
  failure can never truncate or reflow a document somebody else authored;
* every write takes a copy of the file into a session temp directory first, so
  a half-finished save can be explained (and the copy pointed at) rather than
  merely reported;
* a file that is encrypted, missing, read-only, or that pypdf refuses to
  append to is rejected **before** anything is touched, with a reason the UI
  can show;
* only annotations written by the current author can be edited or deleted.

No Qt here: the whole module is testable without a widget.
"""

from __future__ import annotations

import itertools
import logging
import os
import shutil
import tempfile
from contextlib import contextmanager
from datetime import datetime
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Text
from pypdf.generic import (
    ArrayObject,
    FloatObject,
    NameObject,
    TextStringObject,
)

from .pdf_engine import encryption_state, pypdf_available

log = logging.getLogger(__name__)

_session_backup_dir: Path | None = None
# Every write keeps its own copy, so a sequence of edits can each be recovered
# from the session directory rather than only the most recent one.
_backup_counter = itertools.count(1)

# Sticky notes this app writes are small and pinned beside the parent's mark.
_REPLY_SIZE = 20.0


class AnnotationWriteError(Exception):
    """A write was refused or failed; ``str(...)`` is shown to the user."""


def default_author() -> str:
    """Who new annotations are attributed to when nothing is configured."""
    for name in (os.environ.get("USERNAME"), os.environ.get("USER")):
        if name and name.strip():
            return name.strip()
    try:
        return os.getlogin()
    except OSError:
        return "User"


def session_backup_dir() -> Path:
    """A per-session temp directory holding pre-write copies of edited PDFs."""
    global _session_backup_dir
    if _session_backup_dir is None or not _session_backup_dir.exists():
        _session_backup_dir = Path(
            tempfile.mkdtemp(prefix="mdviewer-pdf-annot-")
        )
    return _session_backup_dir


def cleanup_session_backups() -> None:
    """Drop the session's backup copies; safe to call more than once."""
    global _session_backup_dir
    if _session_backup_dir is not None:
        shutil.rmtree(_session_backup_dir, ignore_errors=True)
        _session_backup_dir = None


def backup(path) -> Path | None:
    """Copy *path* into the session backup directory before it is modified.

    Each write gets its own numbered copy: a single ``{stem}-{pid}`` name would
    have every edit overwrite the previous snapshot, which defeats the point of
    keeping one at all.
    """
    source = Path(path)
    try:
        stamp = datetime.now().strftime("%H%M%S")
        target = session_backup_dir() / (
            f"{source.stem}-{os.getpid()}-{stamp}-{next(_backup_counter):03d}"
            f"{source.suffix}"
        )
        shutil.copy2(source, target)
        return target
    except OSError:
        return None


LOCKED_MESSAGE = "檔案正被其他程式使用，無法寫入"


def _is_locked(exc: BaseException) -> bool:
    """Whether *exc* means another program holds the file open exclusively."""
    if isinstance(exc, PermissionError):
        return True
    return isinstance(exc, OSError) and getattr(exc, "winerror", None) in (32, 33)


@contextmanager
def _wrapped(what: str):
    """Turn any PDF engine failure inside the block into an AnnotationWriteError.

    The callers in ``MainWindow`` only handle ``AnnotationWriteError``; a raw
    engine exception escaping from here would reach the reader as an
    unhandled traceback instead of a message.
    """
    try:
        yield
    except AnnotationWriteError:
        raise
    except Exception as exc:
        if _is_locked(exc):
            raise AnnotationWriteError(f"{LOCKED_MESSAGE}：{exc}") from exc
        raise AnnotationWriteError(f"{what}失敗：{exc}") from exc


def _pdf_now() -> str:
    return datetime.now().strftime("D:%Y%m%d%H%M%S")


def writable_reason(path, password: str = "") -> str | None:
    """Why annotations cannot be written to *path*, or None when they can.

    Checked up front so the UI can disable the reply box with a reason instead
    of letting the user type a comment that will be thrown away on save.
    """
    if not pypdf_available():
        return "未安裝 PDF 寫入引擎，無法寫入註解"
    if not path:
        return "尚未開啟 PDF"
    file_path = Path(path)
    if not file_path.exists():
        return "檔案不存在"
    if not os.access(file_path, os.W_OK):
        return "檔案為唯讀，無法寫入註解"
    try:
        encrypted, needs_password = encryption_state(file_path)
        if encrypted or needs_password:
            return "此 PDF 已加密，無法寫入註解"
        PdfWriter(str(file_path), incremental=True)
        PdfReader(str(file_path))
    except Exception as exc:
        if _is_locked(exc):
            return LOCKED_MESSAGE
        return "無法讀取此 PDF，無法寫入註解"
    return None


def _save_incremental(writer: PdfWriter, path: Path, original: bytes) -> None:
    try:
        buffer = BytesIO()
        writer.write(buffer)
        payload = buffer.getvalue()
        if not payload.startswith(original):
            raise AnnotationWriteError("此 PDF 不支援增量儲存，無法安全寫入註解")
        with open(path, "r+b") as handle:
            handle.seek(0)
            handle.write(payload)
            handle.truncate()
    except AnnotationWriteError:
        raise
    except Exception as exc:
        if _is_locked(exc):
            raise AnnotationWriteError(f"{LOCKED_MESSAGE}：{exc}") from exc
        raise AnnotationWriteError(f"儲存註解失敗：{exc}") from exc


def _locate(writer: PdfWriter, xref: int):
    """Return (page_index, annot_object, annot_ref) for *xref*."""
    wanted = int(xref)
    for page_index, page in enumerate(writer.pages):
        annots = page.get("/Annots") or []
        for annot_ref in annots:
            ident = getattr(annot_ref, "idnum", None)
            if ident is not None and int(ident) == wanted:
                return page_index, annot_ref.get_object(), annot_ref
    return None, None, None


def _owned_by(annot, author: str) -> bool:
    try:
        title = str(annot.get("/T") or "").strip()
    except Exception:
        return False
    return bool(author) and title == author.strip()


def _open_for_write(path, password: str):
    reason = writable_reason(path, password)
    if reason:
        raise AnnotationWriteError(reason)
    try:
        original = Path(path).read_bytes()
        writer = PdfWriter(str(path), incremental=True)
        return writer, original
    except Exception as exc:
        raise AnnotationWriteError(f"無法開啟 PDF：{exc}") from exc


def add_reply(
    path,
    parent_xref: int,
    text: str,
    author: str,
    password: str = "",
) -> int:
    """Append a ``Text`` annotation replying to *parent_xref*; return its xref.

    The reply is written the way Acrobat writes one: a sticky note carrying
    ``/IRT`` to its parent, the parent's colour, and the author's name, saved
    incrementally so the rest of the file is untouched.
    """
    body = str(text or "").strip()
    if not body:
        raise AnnotationWriteError("回覆內容不可空白")
    file_path = Path(path)
    backup(file_path)
    writer, original = _open_for_write(file_path, password)
    try:
        with _wrapped("建立回覆"):
            page_index, parent, parent_ref = _locate(writer, int(parent_xref))
            if parent is None:
                raise AnnotationWriteError("找不到要回覆的註解")
            rect = [float(v) for v in list(parent.get("/Rect") or [0, 0, 20, 20])[:4]]
            llx, _lly, _urx, ury = min(rect[0], rect[2]), min(rect[1], rect[3]), max(
                rect[0], rect[2]
            ), max(rect[1], rect[3])
            reply_rect = (llx, ury - _REPLY_SIZE, llx + _REPLY_SIZE, ury)
            annot = Text(rect=reply_rect, text=body, open=False)
            added = writer.add_annotation(page_number=page_index, annotation=annot)
            added_obj = added.get_object() if hasattr(added, "get_object") else added
            added_obj[NameObject("/T")] = TextStringObject(str(author or "").strip())
            added_obj[NameObject("/Contents")] = TextStringObject(body)
            added_obj[NameObject("/M")] = TextStringObject(_pdf_now())
            if parent_ref is not None:
                added_obj[NameObject("/IRT")] = parent_ref
            color = parent.get("/C")
            if color:
                try:
                    added_obj[NameObject("/C")] = ArrayObject(
                        [FloatObject(float(c)) for c in list(color)[:3]]
                    )
                except Exception:
                    log.warning("add_reply: optional operation failed", exc_info=True)
            new_xref = int(getattr(added, "idnum", 0) or 0)
            if not new_xref:
                # Fall back to the newest /Annots entry.
                annots = writer.pages[page_index].get("/Annots") or []
                new_xref = int(getattr(annots[-1], "idnum", 0) or 0)
            _save_incremental(writer, file_path, original)
        return new_xref
    finally:
        pass


def edit_annotation(
    path,
    xref: int,
    text: str,
    author: str,
    password: str = "",
) -> None:
    """Replace the text of an annotation *author* wrote."""
    body = str(text or "").strip()
    if not body:
        raise AnnotationWriteError("註解內容不可空白")
    file_path = Path(path)
    backup(file_path)
    writer, original = _open_for_write(file_path, password)
    try:
        with _wrapped("編輯註解"):
            _page, annot, _ref = _locate(writer, int(xref))
            if annot is None:
                raise AnnotationWriteError("找不到要編輯的註解")
            if not _owned_by(annot, author):
                raise AnnotationWriteError("只能編輯自己建立的註解")
            annot[NameObject("/Contents")] = TextStringObject(body)
            annot[NameObject("/M")] = TextStringObject(_pdf_now())
            # /RC would otherwise keep showing the old text in Acrobat.
            try:
                if "/RC" in annot:
                    del annot["/RC"]
            except Exception:
                log.warning("edit_annotation: optional operation failed", exc_info=True)
            _save_incremental(writer, file_path, original)
    finally:
        pass


def delete_annotation(path, xref: int, author: str, password: str = "") -> None:
    """Remove an annotation *author* wrote."""
    file_path = Path(path)
    backup(file_path)
    writer, original = _open_for_write(file_path, password)
    try:
        with _wrapped("刪除註解"):
            page_index, annot, annot_ref = _locate(writer, int(xref))
            if annot is None:
                raise AnnotationWriteError("找不到要刪除的註解")
            if not _owned_by(annot, author):
                raise AnnotationWriteError("只能刪除自己建立的註解")
            page = writer.pages[page_index]
            drop = {int(xref)}
            popup = annot.get("/Popup")
            popup_id = getattr(popup, "idnum", None) if popup is not None else None
            if popup_id is not None:
                drop.add(int(popup_id))
            # Replies hang off /IRT; removing a parent also removes its thread.
            changed = True
            annots = list(page.get("/Annots") or [])
            while changed:
                changed = False
                for item in annots:
                    ident = getattr(item, "idnum", None)
                    if ident is None or int(ident) in drop:
                        continue
                    try:
                        obj = item.get_object()
                    except Exception:
                        continue
                    irt = obj.get("/IRT")
                    irt_id = getattr(irt, "idnum", None)
                    if irt_id is not None and int(irt_id) in drop:
                        drop.add(int(ident))
                        reply_popup = obj.get("/Popup")
                        reply_popup_id = getattr(reply_popup, "idnum", None)
                        if reply_popup_id is not None:
                            drop.add(int(reply_popup_id))
                        changed = True
            remaining = ArrayObject()
            for item in annots:
                ident = getattr(item, "idnum", None)
                if ident is not None and int(ident) in drop:
                    continue
                remaining.append(item)
            page[NameObject("/Annots")] = remaining
            _save_incremental(writer, file_path, original)
    finally:
        pass


def owns(entry, author: str) -> bool:
    """Whether *author* may edit/delete the extracted annotation *entry*."""
    return bool(author) and str(entry.author or "").strip() == str(author).strip()
