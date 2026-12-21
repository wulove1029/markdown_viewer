"""Preview-first cross-file replace with strict open-tab and disk safety.

Open tabs that own a ``QTextDocument`` are the source of truth: replacements
are applied in memory inside one undo block and the disk file is left alone.
Closed files are decoded with the original encoding and line endings, then
rewritten atomically after a fresh mtime/size check. Read-only files,
symlinks, UNC paths, and binary or undecodable files are skipped by default.
"""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QStandardPaths
from PySide6.QtGui import QTextCursor, QTextDocument

from .atomic_io import atomic_write_bytes, atomic_write_text, sha256_hex
from .document_libraries import load_excluded_folders, prune_directory_names
from .file_types import document_kind
from .i18n import t
from .md_converter import read_text_detailed
from .search_index import default_index, path_key
from .settings_store import legacy_data_path

SCOPE_LIBRARY = "library"
SCOPE_FOLDER = "folder"
SCOPE_OPEN_TABS = "open_tabs"

_MAX_PATTERN_LENGTH = 1000
_MAX_MATCHES_PER_FILE = 10_000
_CONTEXT_LIMIT = 140
_BACKUP_FOLDER = "replace-backups"
_MANIFEST_NAME = "manifest.json"
_MANIFEST_VERSION = 1


@dataclass(frozen=True)
class ReplaceFlags:
    case_sensitive: bool = False
    whole_word: bool = False
    regex: bool = False


@dataclass(frozen=True)
class ReplaceScope:
    kind: str
    roots: tuple[Path, ...] = ()
    folder: Path | None = None


@dataclass(frozen=True)
class OpenBuffer:
    """One open tab the planner may treat as the live source of truth."""

    path: Path
    text: str | None = None
    document: Any = None
    wysiwyg_unsynced: bool = False
    encoding: str = "utf-8"
    newline: str = "\n"

    def snapshot_text(self) -> str | None:
        if self.wysiwyg_unsynced:
            return None
        if self.text is not None:
            return self.text
        document = self.document
        if isinstance(document, QTextDocument):
            return document.toPlainText()
        return None


@dataclass(frozen=True)
class MatchPlan:
    index: int
    start: int
    end: int
    line_number: int
    matched: str
    replacement: str
    context: str
    replacement_line: str


@dataclass(frozen=True)
class FilePlan:
    path: Path
    mode: str
    encoding: str
    newline: str
    mtime_ns: int | None
    size: int | None
    text_hash: str
    matches: tuple[MatchPlan, ...]


@dataclass(frozen=True)
class SkipRecord:
    path: Path
    reason: str


@dataclass(frozen=True)
class ReplacePlan:
    query: str
    replacement: str
    flags: ReplaceFlags
    scope: str
    files: tuple[FilePlan, ...] = ()
    skipped: tuple[SkipRecord, ...] = ()
    error: str | None = None
    cancelled: bool = False

    @property
    def match_count(self) -> int:
        return sum(len(item.matches) for item in self.files)

    @property
    def file_count(self) -> int:
        return len(self.files)


@dataclass(frozen=True)
class ModifiedFile:
    path: Path
    mode: str
    replacements: int


@dataclass(frozen=True)
class ReplaceReport:
    modified: tuple[ModifiedFile, ...] = ()
    skipped: tuple[SkipRecord, ...] = ()
    errors: tuple[SkipRecord, ...] = ()
    cancelled: bool = False
    backup_dir: Path | None = None
    manifest_path: Path | None = None
    document_undos: tuple[tuple[Any, str], ...] = ()

    @property
    def replacement_count(self) -> int:
        return sum(item.replacements for item in self.modified)


@dataclass(frozen=True)
class RestoreReport:
    restored: tuple[Path, ...] = ()
    skipped: tuple[SkipRecord, ...] = ()
    errors: tuple[SkipRecord, ...] = ()


def default_backup_root() -> Path:
    base = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppDataLocation
    )
    return legacy_data_path(base) / "markdown-viewer" / _BACKUP_FOLDER


def new_backup_dir(root: Path | None = None) -> Path:
    folder = Path(root) if root is not None else default_backup_root()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    return folder / stamp


def latest_manifest(root: Path | None = None) -> Path | None:
    folder = Path(root) if root is not None else default_backup_root()
    try:
        candidates = sorted(folder.glob(f"*/{_MANIFEST_NAME}"))
    except OSError:
        return None
    return candidates[-1] if candidates else None


def is_unc_path(path: str | Path) -> bool:
    raw = os.fspath(path)
    if raw.startswith(("\\\\", "//")):
        return True
    normalized = raw.replace("/", "\\")
    return normalized.startswith(("\\\\?\\UNC\\", "\\\\.\\UNC\\"))


def compile_query(
    query: str, flags: ReplaceFlags
) -> tuple[re.Pattern[str] | None, str | None]:
    """Compile *query* or return a user-facing error. Never raises ``re.error``."""
    if not query:
        return None, t("replace.empty_query")
    if len(query) > _MAX_PATTERN_LENGTH:
        return None, t("replace.pattern_too_long")
    try:
        source = query if flags.regex else re.escape(query)
        if flags.whole_word:
            source = rf"(?<!\w)(?:{source})(?!\w)"
        re_flags = 0 if flags.case_sensitive else re.IGNORECASE
        return re.compile(source, re_flags), None
    except re.error as exc:
        return None, t("replace.error.regex", detail=str(exc))


def _clip(text: str) -> str:
    compact = text.replace("\n", "↵")
    if len(compact) <= _CONTEXT_LIMIT:
        return compact
    return compact[: _CONTEXT_LIMIT - 1] + "…"


def _line_bounds(text: str, start: int, end: int) -> tuple[int, int, int]:
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    if line_end < 0:
        line_end = len(text)
    line_number = text.count("\n", 0, start) + 1
    return line_start, line_end, line_number


def _expand_replacement(
    match: re.Match[str], replacement: str, flags: ReplaceFlags
) -> str:
    if not flags.regex:
        return replacement
    try:
        return match.expand(replacement)
    except (re.error, IndexError, ValueError) as exc:
        raise ValueError(t("replace.error.replacement", detail=str(exc))) from exc


def find_matches(
    text: str, pattern: re.Pattern[str], replacement: str, flags: ReplaceFlags
) -> tuple[MatchPlan, ...]:
    """Return non-empty matches, capped so a pathological pattern cannot run away."""
    matches: list[MatchPlan] = []
    for found in pattern.finditer(text):
        if found.start() == found.end():
            continue
        if len(matches) >= _MAX_MATCHES_PER_FILE:
            break
        replaced = _expand_replacement(found, replacement, flags)
        line_start, line_end, line_number = _line_bounds(
            text, found.start(), found.end()
        )
        context = text[line_start:line_end]
        prefix = text[line_start:found.start()]
        suffix = text[found.end():line_end]
        if found.start() < line_start or found.end() > line_end:
            context = text[found.start():found.end()]
            replacement_line = replaced
        else:
            replacement_line = prefix + replaced + suffix
        matches.append(
            MatchPlan(
                index=len(matches),
                start=found.start(),
                end=found.end(),
                line_number=line_number,
                matched=found.group(0),
                replacement=replaced,
                context=_clip(context),
                replacement_line=_clip(replacement_line),
            )
        )
    return tuple(matches)


def apply_matches(
    text: str, matches: Iterable[MatchPlan], selected: set[int] | None = None
) -> str:
    """Rebuild *text*, replacing only the selected match indexes."""
    parts: list[str] = []
    cursor = 0
    for match in matches:
        if match.start < cursor:
            continue
        parts.append(text[cursor:match.start])
        if selected is None or match.index in selected:
            parts.append(match.replacement)
        else:
            parts.append(text[match.start:match.end])
        cursor = match.end
    parts.append(text[cursor:])
    return "".join(parts)


def _is_read_only(path: Path) -> bool:
    try:
        mode = path.stat().st_mode
    except OSError:
        return True
    if not os.access(path, os.W_OK):
        return True
    return not bool(mode & stat.S_IWRITE)


def _safety_skip(path: Path, *, must_exist: bool) -> str | None:
    if is_unc_path(path):
        return t("replace.skip.unc")
    try:
        if path.is_symlink():
            return t("replace.skip.symlink")
    except OSError as exc:
        return str(exc)
    if must_exist and not path.exists():
        return t("replace.skip.missing")
    if path.exists() and _is_read_only(path):
        return t("replace.skip.read_only")
    return None


def _read_disk_text(path: Path) -> tuple[str, str, str] | str:
    """Return (text, encoding, newline) or a skip reason."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return str(exc)
    if b"\x00" in raw:
        return t("replace.skip.binary")
    detailed = read_text_detailed(path)
    if detailed is None:
        return t("replace.skip.binary")
    return detailed


def _stat_version(path: Path) -> tuple[int, int] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def _buffer_map(open_buffers: Iterable[OpenBuffer]) -> dict[str, OpenBuffer]:
    mapped: dict[str, OpenBuffer] = {}
    for buffer in open_buffers:
        mapped[path_key(buffer.path)] = buffer
    return mapped


def _scope_roots(scope: ReplaceScope) -> tuple[list[Path], str | None]:
    if scope.kind == SCOPE_OPEN_TABS:
        return [], None
    if scope.kind == SCOPE_FOLDER:
        if scope.folder is None:
            return [], t("replace.no_folder")
        return [Path(scope.folder)], None
    roots = [Path(root) for root in scope.roots]
    if not roots:
        return [], t("replace.no_library")
    return roots, None


def _walk_text_files(
    roots: Iterable[Path],
    should_cancel: Callable[[], bool],
    skipped: list[SkipRecord],
) -> list[Path]:
    found: list[Path] = []
    seen: set[str] = set()
    try:
        excluded = load_excluded_folders()
    except Exception:
        excluded = []
    for root in roots:
        if should_cancel():
            return found
        if is_unc_path(root):
            skipped.append(SkipRecord(Path(root), t("replace.skip.unc")))
            continue
        try:
            if not root.is_dir():
                skipped.append(SkipRecord(Path(root), t("replace.skip.missing")))
                continue
        except OSError as exc:
            skipped.append(SkipRecord(Path(root), str(exc)))
            continue

        def on_walk_error(error: OSError, fallback: Path = root) -> None:
            skipped.append(
                SkipRecord(
                    Path(error.filename) if error.filename else fallback,
                    str(error),
                )
            )

        for dirpath, dirnames, filenames in os.walk(root, onerror=on_walk_error):
            if should_cancel():
                return found
            relative_parent = Path(dirpath).relative_to(root)
            prune_directory_names(dirnames, relative_parent, excluded)
            for filename in filenames:
                if should_cancel():
                    return found
                if document_kind(filename) not in ("markdown", "text"):
                    continue
                path = Path(dirpath) / filename
                key = path_key(path)
                if key in seen:
                    continue
                seen.add(key)
                found.append(path)
    return found


def _plan_one_file(
    path: Path,
    buffer: OpenBuffer | None,
    pattern: re.Pattern[str],
    replacement: str,
    flags: ReplaceFlags,
) -> FilePlan | SkipRecord | None:
    use_document = buffer is not None and (
        buffer.wysiwyg_unsynced or buffer.snapshot_text() is not None
    )
    if buffer is not None and buffer.wysiwyg_unsynced:
        return SkipRecord(path, t("replace.skip.wysiwyg"))

    if use_document:
        reason = _safety_skip(path, must_exist=False)
        if reason == t("replace.skip.unc") or reason == t("replace.skip.symlink"):
            return SkipRecord(path, reason)
        text = buffer.snapshot_text() if buffer is not None else None
        if text is None:
            return SkipRecord(path, t("replace.skip.wysiwyg"))
        encoding = buffer.encoding if buffer is not None else "utf-8"
        newline = buffer.newline if buffer is not None else "\n"
        mode = "document"
        version = _stat_version(path)
    else:
        reason = _safety_skip(path, must_exist=True)
        if reason:
            return SkipRecord(path, reason)
        loaded = _read_disk_text(path)
        if isinstance(loaded, str):
            return SkipRecord(path, loaded)
        text, encoding, newline = loaded
        mode = "disk"
        version = _stat_version(path)

    try:
        matches = find_matches(text, pattern, replacement, flags)
    except ValueError as exc:
        return SkipRecord(path, str(exc))
    if not matches:
        return None
    mtime_ns, size = version if version is not None else (None, None)
    return FilePlan(
        path=path,
        mode=mode,
        encoding=encoding,
        newline=newline,
        mtime_ns=mtime_ns,
        size=size,
        text_hash=sha256_hex(text.encode("utf-8")),
        matches=matches,
    )


def plan_replace(
    query: str,
    replacement: str,
    flags: ReplaceFlags,
    scope: ReplaceScope,
    open_buffers: Iterable[OpenBuffer] = (),
    *,
    should_cancel: Callable[[], bool] | None = None,
) -> ReplacePlan:
    """Build a preview plan. This function never writes files or documents."""
    cancelled = should_cancel or (lambda: False)
    pattern, error = compile_query(query, flags)
    if error or pattern is None:
        return ReplacePlan(
            query=query,
            replacement=replacement,
            flags=flags,
            scope=scope.kind,
            error=error or t("replace.error.regex", detail=""),
        )

    buffers = _buffer_map(open_buffers)
    skipped: list[SkipRecord] = []
    roots, scope_error = _scope_roots(scope)
    if scope_error:
        return ReplacePlan(
            query=query,
            replacement=replacement,
            flags=flags,
            scope=scope.kind,
            error=scope_error,
        )

    if scope.kind == SCOPE_OPEN_TABS:
        candidates = [buffer.path for buffer in buffers.values()]
    else:
        candidates = _walk_text_files(roots, cancelled, skipped)
        if cancelled():
            return ReplacePlan(
                query=query,
                replacement=replacement,
                flags=flags,
                scope=scope.kind,
                cancelled=True,
            )
        # An open unsaved buffer can still match even when the disk file is gone.
        for buffer in buffers.values():
            key = path_key(buffer.path)
            if any(path_key(path) == key for path in candidates):
                continue
            if is_unc_path(buffer.path):
                continue
            if scope.kind == SCOPE_FOLDER and scope.folder is not None:
                if is_unc_path(scope.folder):
                    continue
                try:
                    buffer.path.resolve().relative_to(Path(scope.folder).resolve())
                except (OSError, ValueError):
                    continue
            elif scope.kind == SCOPE_LIBRARY:
                inside = False
                for root in roots:
                    if is_unc_path(root):
                        continue
                    try:
                        buffer.path.resolve().relative_to(Path(root).resolve())
                        inside = True
                        break
                    except (OSError, ValueError):
                        continue
                if not inside:
                    continue
            candidates.append(buffer.path)

    files: list[FilePlan] = []
    for path in sorted(candidates, key=lambda item: str(item).casefold()):
        if cancelled():
            return ReplacePlan(
                query=query,
                replacement=replacement,
                flags=flags,
                scope=scope.kind,
                files=tuple(files),
                skipped=tuple(skipped),
                cancelled=True,
            )
        planned = _plan_one_file(
            path, buffers.get(path_key(path)), pattern, replacement, flags
        )
        if planned is None:
            continue
        if isinstance(planned, SkipRecord):
            skipped.append(planned)
            continue
        files.append(planned)

    return ReplacePlan(
        query=query,
        replacement=replacement,
        flags=flags,
        scope=scope.kind,
        files=tuple(files),
        skipped=tuple(skipped),
    )


def _selected_indexes(
    file_plan: FilePlan, selection: Mapping[str, set[int]] | None
) -> set[int]:
    if selection is None:
        return {match.index for match in file_plan.matches}
    chosen = selection.get(path_key(file_plan.path))
    if chosen is None:
        return set()
    return {index for index in chosen if 0 <= index < len(file_plan.matches)}


def _slices_match(text: str, matches: Iterable[MatchPlan], selected: set[int]) -> bool:
    for match in matches:
        if match.index not in selected:
            continue
        if text[match.start:match.end] != match.matched:
            return False
    return True


def _encode_replaced(text: str, encoding: str, newline: str) -> bytes | None:
    payload = text if newline == "\n" else text.replace("\n", newline)
    try:
        return payload.encode(encoding)
    except (LookupError, UnicodeEncodeError):
        return None


def _cursor_slice(document: QTextDocument, start: int, end: int) -> str:
    cursor = QTextCursor(document)
    cursor.setPosition(start)
    cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
    return cursor.selectedText().replace("\u2029", "\n")


def _apply_document(
    document: QTextDocument, matches: tuple[MatchPlan, ...], selected: set[int]
) -> str | None:
    """Apply selected matches in one undo block. Return a skip reason on drift."""
    text = document.toPlainText()
    if not _slices_match(text, matches, selected):
        return t("replace.skip.drift")
    was_modified = document.isModified()
    cursor = QTextCursor(document)
    cursor.beginEditBlock()
    drifted = False
    applied = 0
    try:
        for match in reversed(matches):
            if match.index not in selected:
                continue
            current = _cursor_slice(document, match.start, match.end)
            if current != match.matched:
                drifted = True
                break
            cursor.setPosition(match.start)
            cursor.setPosition(match.end, QTextCursor.MoveMode.KeepAnchor)
            cursor.insertText(match.replacement)
            applied += 1
    finally:
        cursor.endEditBlock()
    if drifted:
        # An empty edit block adds no undo item; undoing then would revert
        # an earlier user edit instead of this replace.
        if applied and document.isUndoAvailable():
            document.undo()
        document.setModified(was_modified)
        return t("replace.skip.drift")
    document.setModified(True)
    return None


def _backup_name(index: int, path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix not in {".md", ".markdown", ".txt"}:
        suffix = ".txt"
    return f"{index:04d}{suffix}"


def _write_manifest(backup_dir: Path, payload: dict[str, Any]) -> Path:
    manifest = backup_dir / _MANIFEST_NAME
    atomic_write_text(
        manifest,
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        backup=False,
    )
    return manifest


@dataclass
class ReplaceJob:
    """Apply a preview plan one file at a time so the UI can cancel between files."""

    plan: ReplacePlan
    selection: Mapping[str, set[int]] | None = None
    documents: Mapping[str, Any] = field(default_factory=dict)
    backup_dir: Path | None = None
    index: Any = None

    def __post_init__(self) -> None:
        self._files = [
            item
            for item in self.plan.files
            if _selected_indexes(item, self.selection)
        ]
        self._cursor = 0
        self._backup_index = 0
        self._modified: list[ModifiedFile] = []
        self._skipped: list[SkipRecord] = list(self.plan.skipped)
        self._errors: list[SkipRecord] = []
        self._manifest_files: list[dict[str, Any]] = []
        self._document_undos: list[tuple[Any, str]] = []
        self._cancelled = False
        self._finished = False
        self._manifest_path: Path | None = None
        self._content_index = default_index if self.index is None else self.index
        if self.plan.error:
            self._errors.append(SkipRecord(Path("."), self.plan.error))
            self._files = []

    @property
    def total(self) -> int:
        return len(self._files)

    @property
    def done(self) -> int:
        return self._cursor

    @property
    def finished(self) -> bool:
        return self._finished

    def cancel(self) -> None:
        self._cancelled = True

    def step(self) -> bool:
        """Apply the next file. Return True when more files remain."""
        if self._finished:
            return False
        if self._cancelled or self._cursor >= len(self._files):
            self._finish()
            return False
        file_plan = self._files[self._cursor]
        self._cursor += 1
        self._apply(file_plan)
        if self._cursor >= len(self._files):
            self._finish()
            return False
        return True

    def report(self) -> ReplaceReport:
        if not self._finished:
            self._finish()
        return ReplaceReport(
            modified=tuple(self._modified),
            skipped=tuple(self._skipped),
            errors=tuple(self._errors),
            cancelled=self._cancelled,
            backup_dir=self.backup_dir if self._manifest_path else None,
            manifest_path=self._manifest_path,
            document_undos=tuple(self._document_undos),
        )

    def _apply(self, file_plan: FilePlan) -> None:
        selected = _selected_indexes(file_plan, self.selection)
        if not selected:
            return
        if file_plan.mode == "document":
            self._apply_open(file_plan, selected)
            return
        self._apply_disk(file_plan, selected)

    def _apply_open(self, file_plan: FilePlan, selected: set[int]) -> None:
        document = self.documents.get(path_key(file_plan.path))
        if not isinstance(document, QTextDocument):
            self._skipped.append(
                SkipRecord(file_plan.path, t("replace.skip.wysiwyg"))
            )
            return
        reason = _apply_document(document, file_plan.matches, selected)
        if reason:
            self._skipped.append(SkipRecord(file_plan.path, reason))
            return
        self._content_index.invalidate(file_plan.path)
        self._modified.append(
            ModifiedFile(file_plan.path, "document", len(selected))
        )
        self._document_undos.append((document, document.toPlainText()))
        self._manifest_files.append(
            {
                "path": str(file_plan.path),
                "mode": "document",
                "replacements": len(selected),
            }
        )

    def _apply_disk(self, file_plan: FilePlan, selected: set[int]) -> None:
        path = file_plan.path
        reason = _safety_skip(path, must_exist=True)
        if reason:
            self._skipped.append(SkipRecord(path, reason))
            return
        version = _stat_version(path)
        if version is None:
            self._skipped.append(SkipRecord(path, t("replace.skip.missing")))
            return
        mtime_ns, size = version
        if file_plan.mtime_ns != mtime_ns or file_plan.size != size:
            self._skipped.append(SkipRecord(path, t("replace.skip.external")))
            return
        loaded = _read_disk_text(path)
        if isinstance(loaded, str):
            self._skipped.append(SkipRecord(path, loaded))
            return
        text, encoding, newline = loaded
        if not _slices_match(text, file_plan.matches, selected):
            self._skipped.append(SkipRecord(path, t("replace.skip.drift")))
            return
        replaced = apply_matches(text, file_plan.matches, selected)
        encoded = _encode_replaced(replaced, encoding, newline)
        if encoded is None:
            self._errors.append(
                SkipRecord(path, t("replace.skip.encoding", encoding=encoding))
            )
            return
        try:
            original = path.read_bytes()
        except OSError as exc:
            self._errors.append(SkipRecord(path, str(exc)))
            return
        version_after = _stat_version(path)
        if version_after != version:
            self._skipped.append(SkipRecord(path, t("replace.skip.external")))
            return
        backup_dir = self._ensure_backup_dir()
        self._backup_index += 1
        backup_name = _backup_name(self._backup_index, path)
        try:
            atomic_write_bytes(backup_dir / backup_name, original, backup=False)
            atomic_write_bytes(path, encoded, backup=False)
        except OSError as exc:
            self._errors.append(SkipRecord(path, str(exc)))
            return
        self._content_index.invalidate(path)
        self._modified.append(ModifiedFile(path, "disk", len(selected)))
        self._manifest_files.append(
            {
                "path": str(path),
                "mode": "disk",
                "backup": backup_name,
                "encoding": encoding,
                "newline": newline,
                "mtime_ns": mtime_ns,
                "size": size,
                "replacements": len(selected),
            }
        )

    def _ensure_backup_dir(self) -> Path:
        if self.backup_dir is None:
            self.backup_dir = new_backup_dir()
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        return self.backup_dir

    def _finish(self) -> None:
        if self._finished:
            return
        self._finished = True
        if not self._manifest_files:
            return
        backup_dir = self._ensure_backup_dir()
        payload = {
            "version": _MANIFEST_VERSION,
            "created": datetime.now().isoformat(timespec="seconds"),
            "query": self.plan.query,
            "replacement": self.plan.replacement,
            "cancelled": self._cancelled,
            "files": self._manifest_files,
        }
        try:
            self._manifest_path = _write_manifest(backup_dir, payload)
        except OSError as exc:
            self._errors.append(SkipRecord(backup_dir, str(exc)))


def execute_replace(
    plan: ReplacePlan,
    *,
    selection: Mapping[str, set[int]] | None = None,
    documents: Mapping[str, Any] | None = None,
    backup_dir: Path | None = None,
    should_cancel: Callable[[], bool] | None = None,
    on_progress: Callable[[int, int, Path], None] | None = None,
    index: Any = None,
) -> ReplaceReport:
    """Execute a preview plan, checking cancellation between files."""
    job = ReplaceJob(
        plan,
        selection=selection,
        documents=documents or {},
        backup_dir=backup_dir,
        index=index,
    )
    cancelled = should_cancel or (lambda: False)
    while True:
        if cancelled():
            job.cancel()
            job.step()
            break
        if on_progress is not None and job.done < job.total:
            on_progress(job.done, job.total, job._files[job.done].path)
        more = job.step()
        if not more:
            break
    return job.report()


def restore_backup(manifest_path: str | Path, *, index: Any = None) -> RestoreReport:
    """Restore disk files listed in *manifest_path* with atomic writes."""
    path = Path(manifest_path)
    if path.is_dir():
        path = path / _MANIFEST_NAME
    content_index = default_index if index is None else index
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return RestoreReport(errors=(SkipRecord(path, str(exc)),))
    files = payload.get("files") if isinstance(payload, dict) else None
    if not isinstance(files, list):
        return RestoreReport(errors=(SkipRecord(path, t("replace.restore_invalid")),))

    restored: list[Path] = []
    skipped: list[SkipRecord] = []
    errors: list[SkipRecord] = []
    root = path.parent
    for entry in files:
        if not isinstance(entry, dict):
            errors.append(SkipRecord(path, t("replace.restore_invalid")))
            continue
        target = Path(str(entry.get("path") or ""))
        if entry.get("mode") != "disk":
            skipped.append(SkipRecord(target, t("replace.skip.document_undo")))
            continue
        reason = _safety_skip(target, must_exist=False)
        if reason and reason != t("replace.skip.missing"):
            skipped.append(SkipRecord(target, reason))
            continue
        if target.exists() and _is_read_only(target):
            skipped.append(SkipRecord(target, t("replace.skip.read_only")))
            continue
        backup_name = entry.get("backup")
        if not isinstance(backup_name, str) or not backup_name:
            errors.append(SkipRecord(target, t("replace.restore_invalid")))
            continue
        backup_file = root / backup_name
        try:
            data = backup_file.read_bytes()
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(target, data, backup=False)
        except OSError as exc:
            errors.append(SkipRecord(target, str(exc)))
            continue
        content_index.invalidate(target)
        restored.append(target)
    return RestoreReport(
        restored=tuple(restored),
        skipped=tuple(skipped),
        errors=tuple(errors),
    )


def undo_open_documents(
    records: Iterable[tuple[Any, str]],
) -> tuple[int, tuple[SkipRecord, ...]]:
    """Undo in-memory replacements that are still the latest document text."""
    undone = 0
    skipped: list[SkipRecord] = []
    for document, expected in records:
        if not isinstance(document, QTextDocument):
            continue
        if document.toPlainText() != expected or not document.isUndoAvailable():
            skipped.append(
                SkipRecord(Path("."), t("replace.skip.document_changed"))
            )
            continue
        document.undo()
        undone += 1
    return undone, tuple(skipped)
