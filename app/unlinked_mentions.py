"""Find library paragraphs that name the current note without a link."""

from __future__ import annotations

import logging
import os
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .document_libraries import load_excluded_folders, should_skip_directory
from .file_types import MARKDOWN_EXTENSIONS
from .links import WIKILINK_RE
from .md_converter import mask_markdown_code
from .web_security import is_network_path_link

log = logging.getLogger(__name__)

_MAX_FILES = 8000
_MAX_BYTES = 2 * 1024 * 1024
_MAX_MENTIONS = 200
_H1_RE = re.compile(r"^#[ \t]+(.+?)\s*$", re.MULTILINE)
_MD_LINK_RE = re.compile(r"!?\[[^\]\n]*\]\([^)\n]*\)")
_MD_REF_RE = re.compile(r"!?\[[^\]\n]*\]\[[^\]\n]*\]")
_ASCII_WORD = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]*$")


@dataclass(frozen=True)
class UnlinkedMention:
    path: str
    line: int
    snippet: str
    needle: str


def is_unsafe_mention_path(path: str | Path | None) -> bool:
    if path is None:
        return True
    text = str(path).strip()
    if not text:
        return True
    return is_network_path_link(text)


def resolved_mention_path(path: str | Path | None) -> Path | None:
    """Resolve *path* and reject UNC / device targets after symlink expansion."""
    if path is None or is_unsafe_mention_path(path):
        return None
    try:
        resolved = Path(path).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return None
    if is_unsafe_mention_path(resolved):
        return None
    return resolved


def document_needles(path: str | Path, text: str | None = None) -> tuple[str, ...]:
    """Return the H1 title and filename stem used as mention needles."""
    needles: list[str] = []
    seen: set[str] = set()
    source = text if isinstance(text, str) else _read_local_text(path)
    if source:
        match = _H1_RE.search(mask_markdown_code(source))
        if match:
            title = " ".join(match.group(1).split())
            if title:
                needles.append(title)
                seen.add(title.casefold())
    try:
        stem = Path(path).stem
    except (TypeError, ValueError):
        stem = ""
    if stem and stem.casefold() not in seen:
        needles.append(stem)
    return tuple(needles)


def mask_linked_spans(text: str) -> str:
    """Blank wiki and Markdown links so their labels are not unlinked hits."""
    masked = mask_markdown_code(text or "")
    masked = WIKILINK_RE.sub(lambda match: " " * len(match.group(0)), masked)
    masked = _MD_LINK_RE.sub(lambda match: " " * len(match.group(0)), masked)
    masked = _MD_REF_RE.sub(lambda match: " " * len(match.group(0)), masked)
    return masked


def find_unlinked_mentions_in_text(
    text: str, needles: tuple[str, ...] | list[str]
) -> list[tuple[int, str, str]]:
    """Return ``(line, snippet, needle)`` for unlinked hits in *text*."""
    cleaned = tuple(
        needle.strip()
        for needle in needles
        if isinstance(needle, str) and needle.strip()
    )
    if not cleaned or not isinstance(text, str) or not text:
        return []
    masked = mask_linked_spans(text)
    original_lines = text.splitlines()
    hits: list[tuple[int, str, str]] = []
    seen_lines: set[int] = set()
    for index, line in enumerate(masked.splitlines(), start=1):
        for needle in cleaned:
            if not _line_mentions(line, needle):
                continue
            if index in seen_lines:
                break
            seen_lines.add(index)
            raw = (
                original_lines[index - 1]
                if index <= len(original_lines)
                else line
            )
            snippet = raw.strip()
            hits.append((index, snippet[:160], needle))
            break
    return hits


def scan_unlinked_mentions(
    current_path: str | Path,
    roots,
    *,
    current_text: str | None = None,
    needles: tuple[str, ...] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> list[UnlinkedMention]:
    """Scan library Markdown for unlinked mentions of the current note.

    *should_cancel* is polled while walking and before each file is read; a
    cancelled scan returns ``[]``.
    """
    current = resolved_mention_path(current_path)
    if current is None:
        return []
    wanted = needles if needles is not None else document_needles(current, current_text)
    if not wanted:
        return []
    current_key = _path_key(current)
    mentions: list[UnlinkedMention] = []
    for path in _iter_markdown_files(roots, should_cancel):
        if should_cancel is not None and should_cancel():
            return []
        if _path_key(path) == current_key:
            continue
        text = _read_local_text(path)
        if text is None:
            continue
        for line, snippet, needle in find_unlinked_mentions_in_text(text, wanted):
            mentions.append(
                UnlinkedMention(str(path), line, snippet, needle)
            )
            if len(mentions) >= _MAX_MENTIONS:
                return mentions
    mentions.sort(key=lambda item: (Path(item.path).name.casefold(), item.line, item.path))
    return mentions


class UnlinkedMentionScan:
    """Find the unlinked mentions of one document on a daemon thread.

    Holds no Qt object, like ``LinkIndexThread`` in app/window.py. It reports
    ``(self, mentions)`` exactly once, with None when the scan failed or was
    cancelled, so its owner never waits for a report that does not come.
    *key* is the owner's description of the request and is not used here.
    """

    def __init__(self, key, path: str, roots, text: str | None, report):
        self.key = key
        self._path = path
        self._roots = [str(root) for root in roots]
        self._text = text
        self._report = report
        self.cancel = threading.Event()
        self._thread = threading.Thread(target=self._run, name="unlinked-mentions", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def wait(self, timeout_s: float) -> bool:
        """Join for at most *timeout_s*; True when the thread has ended."""
        self._thread.join(timeout_s)
        return not self._thread.is_alive()

    def _run(self) -> None:
        mentions = None
        try:
            found = scan_unlinked_mentions(
                self._path,
                self._roots,
                current_text=self._text,
                needles=document_needles(self._path, self._text),
                should_cancel=self.cancel.is_set,
            )
            if not self.cancel.is_set():
                mentions = found
        except Exception:
            log.warning("Unlinked mention scan failed", exc_info=True)
        finally:
            self._report(self, mentions)


def _line_mentions(line: str, needle: str) -> bool:
    if not line or not needle:
        return False
    if _ASCII_WORD.match(needle):
        pattern = r"(?<![A-Za-z0-9_])" + re.escape(needle) + r"(?![A-Za-z0-9_])"
        return re.search(pattern, line, flags=re.IGNORECASE) is not None
    return needle.casefold() in line.casefold()


def _iter_markdown_files(
    roots, should_cancel: Callable[[], bool] | None = None
) -> list[Path]:
    def cancelled() -> bool:
        return should_cancel is not None and should_cancel()

    files: list[Path] = []
    seen: set[str] = set()
    excluded = load_excluded_folders()
    for root in roots or ():
        if cancelled():
            return []
        root_path = resolved_mention_path(root)
        if root_path is None:
            continue
        try:
            if not root_path.is_dir():
                continue
        except OSError:
            continue
        for dirpath, dirnames, filenames in os.walk(root_path):
            if cancelled():
                return []
            resolved_dir = resolved_mention_path(dirpath)
            if resolved_dir is None:
                dirnames[:] = []
                continue
            try:
                relative_parent = resolved_dir.relative_to(root_path)
            except ValueError:
                relative_parent = Path(dirpath)
            dirnames[:] = [
                name
                for name in dirnames
                if not cancelled()
                and resolved_mention_path(Path(dirpath) / name) is not None
                and not should_skip_directory(relative_parent / name, excluded)
            ]
            for filename in filenames:
                if cancelled():
                    return []
                if Path(filename).suffix.lower() not in MARKDOWN_EXTENSIONS:
                    continue
                path = resolved_mention_path(Path(dirpath) / filename)
                if path is None:
                    continue
                key = _path_key(path)
                if key in seen:
                    continue
                seen.add(key)
                files.append(path)
                if len(files) >= _MAX_FILES:
                    return files
    return files


def _read_local_text(path: str | Path) -> str | None:
    target = resolved_mention_path(path)
    if target is None:
        return None
    try:
        if not target.is_file():
            return None
        if target.stat().st_size > _MAX_BYTES:
            return None
        return target.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None


def _path_key(path: Path) -> str:
    resolved = resolved_mention_path(path)
    if resolved is None:
        return ""
    return os.path.normcase(str(resolved))
