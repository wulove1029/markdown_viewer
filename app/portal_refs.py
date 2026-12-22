"""Sioyek-style portal bindings and in-document reference resolution."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

from PySide6.QtCore import QSettings

from .file_types import MARKDOWN_EXTENSIONS
from .link_preview import allowed_preview_roots
from .links import WIKILINK_RE, split_wikilink_target
from .md_converter import mask_markdown_code
from .settings_store import APP as SETTINGS_APP
from .settings_store import ORG as SETTINGS_ORG
from .web_security import is_network_path_link

PORTAL_BINDINGS_KEY = "portal_bindings"
PORTAL_MODE_KEY = "portal_mode"
PORTAL_BINDINGS_LIMIT = 200
PORTAL_MAX_FILE_BYTES = 2 * 1024 * 1024
_MAX_PATH = 4096
_MAX_ANCHOR = 160
_MD_LINK_RE = re.compile(r"(?<!!)\[[^\]\n]*\]\(([^)\n]+)\)")
_FOOTNOTE_RE = re.compile(r"\[\^([^\]\n]+)\]")
_REF_LINK_RE = re.compile(r"(?<!!)\[[^\]\n]*\]\[([^\]\n]+)\]")
_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)\s*$")
_FOOTNOTE_DEF_RE = re.compile(r"^\[\^([^\]\n]+)\]:")
_REF_DEF_RE = re.compile(r"^\[([^\]\n]+)\]:\s*(\S+)")


@dataclass(frozen=True)
class PortalBinding:
    id: str
    source_path: str
    source_anchor: str
    source_line: int
    target_path: str
    target_anchor: str = ""
    target_line: int = 0
    target_scroll: int = 0


@dataclass(frozen=True)
class PortalTarget:
    path: str
    anchor: str = ""
    line: int = 0
    scroll: int = 0
    reason: str = ""


@dataclass(frozen=True)
class DocumentRef:
    kind: str
    raw: str
    page: str
    heading: str
    line: int


def is_unsafe_portal_path(path: str | Path | None) -> bool:
    if path is None:
        return True
    text = str(path).strip()
    if not text:
        return True
    return is_network_path_link(text)


def resolved_portal_path(path: str | Path | None) -> Path | None:
    """Resolve *path* and reject UNC / device targets after symlink expansion."""
    if path is None or is_unsafe_portal_path(path):
        return None
    try:
        resolved = Path(path).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return None
    if is_unsafe_portal_path(resolved):
        return None
    return resolved


def portal_allowed_roots(
    current_path: str | Path | None,
    library_roots=None,
    library_files: list[Path] | None = None,
) -> list[Path]:
    """Current note folder plus vault roots, matching link-preview bounds."""
    roots = allowed_preview_roots(current_path, library_roots)
    if roots or not library_files:
        return roots
    extras: list[Path] = []
    seen: set[str] = set()
    for item in library_files:
        resolved = resolved_portal_path(item)
        if resolved is None:
            continue
        parent = resolved_portal_path(resolved.parent)
        if parent is None:
            continue
        key = str(parent)
        if key in seen:
            continue
        seen.add(key)
        extras.append(parent)
    return extras


def path_is_within_roots(path: Path, roots: list[Path]) -> bool:
    resolved = resolved_portal_path(path)
    if resolved is None:
        return False
    for root in roots:
        allowed = resolved_portal_path(root)
        if allowed is None:
            continue
        try:
            resolved.relative_to(allowed)
            return True
        except ValueError:
            continue
    return False


def parse_document_refs(
    text: str, *, around_line: int | None = None, window: int = 8
) -> list[DocumentRef]:
    """Collect wiki, Markdown, footnote, and reference-style refs."""
    if not isinstance(text, str) or not text:
        return []
    masked = mask_markdown_code(text)
    refs: list[DocumentRef] = []
    for index, line in enumerate(masked.splitlines(), start=1):
        if around_line is not None and abs(index - around_line) > max(0, int(window)):
            continue
        for match in WIKILINK_RE.finditer(line):
            target = match.group(1).strip()
            page, heading = split_wikilink_target(target)
            refs.append(DocumentRef("wiki", target, page, heading, index))
        for match in _MD_LINK_RE.finditer(line):
            href = match.group(1).strip()
            page, heading = _split_href(href)
            refs.append(DocumentRef("markdown", href, page, heading, index))
        for match in _FOOTNOTE_RE.finditer(line):
            ident = match.group(1).strip()
            if ident:
                refs.append(DocumentRef("footnote", ident, "", ident, index))
        for match in _REF_LINK_RE.finditer(line):
            ident = match.group(1).strip()
            if ident:
                refs.append(DocumentRef("reference", ident, "", ident, index))
    return refs


def resolve_document_ref(
    ref: DocumentRef,
    *,
    current_path: str,
    current_text: str,
    library_files: list[Path] | None = None,
    library_roots=None,
) -> PortalTarget | None:
    """Resolve *ref* to a local file and heading/line. Unsafe paths are dropped."""
    if is_unsafe_portal_path(current_path):
        return None
    if ref.kind == "footnote":
        line = _definition_line(current_text, _FOOTNOTE_DEF_RE, ref.heading)
        if line is None:
            return None
        return PortalTarget(current_path, "", line, 0, "footnote")
    if ref.kind == "reference":
        destination = _reference_destination(current_text, ref.heading)
        if destination is None:
            line = _definition_line(current_text, _REF_DEF_RE, ref.heading)
            if line is None:
                return None
            return PortalTarget(current_path, "", line, 0, "reference")
        page, heading = _split_href(destination)
        return _resolve_page(
            page, heading, current_path, library_files, "reference", library_roots
        )
    if ref.kind in {"wiki", "markdown"}:
        return _resolve_page(
            ref.page, ref.heading, current_path, library_files, ref.kind, library_roots
        )
    return None


def heading_line(text: str, heading: str) -> int | None:
    wanted = " ".join(str(heading or "").split()).casefold()
    if not wanted or not isinstance(text, str):
        return None
    for index, line in enumerate(mask_markdown_code(text).splitlines(), start=1):
        match = _HEADING_RE.match(line)
        if match and " ".join(match.group(2).split()).casefold() == wanted:
            return index
    return None


def choose_portal_target(
    *,
    portal_enabled: bool,
    current_path: str,
    current_anchor: str,
    current_line: int,
    current_text: str,
    bindings: list[PortalBinding],
    library_files: list[Path] | None = None,
    library_roots=None,
) -> PortalTarget | None:
    """Pick a compare-pane jump. Disabled portal mode never returns a target."""
    if not portal_enabled:
        return None
    if is_unsafe_portal_path(current_path):
        return None
    for binding in bindings:
        if not _binding_matches(binding, current_path, current_anchor, current_line):
            continue
        if is_unsafe_portal_path(binding.target_path):
            continue
        return PortalTarget(
            binding.target_path,
            binding.target_anchor,
            binding.target_line,
            binding.target_scroll,
            "binding",
        )
    line = current_line if current_line > 0 else 1
    for ref in parse_document_refs(current_text, around_line=line, window=6):
        resolved = resolve_document_ref(
            ref,
            current_path=current_path,
            current_text=current_text,
            library_files=library_files,
            library_roots=library_roots,
        )
        if resolved is not None:
            return resolved
    return None


class PortalStore:
    def __init__(self, settings: QSettings | None = None, limit: int = PORTAL_BINDINGS_LIMIT):
        self._settings = settings
        self.limit = max(1, int(limit))
        self.items: list[PortalBinding] = []
        self.load()

    def load(self) -> None:
        raw = _settings(self._settings).value(PORTAL_BINDINGS_KEY)
        payload = _json_list(raw)
        self.items = []
        if payload is None:
            return
        for value in payload:
            binding = _binding_from_json(value)
            if binding is not None and all(existing.id != binding.id for existing in self.items):
                self.items.append(binding)
            if len(self.items) >= self.limit:
                break

    def add(self, binding: PortalBinding) -> PortalBinding | None:
        cleaned = _clean_binding(binding)
        if cleaned is None:
            return None
        self.items = [item for item in self.items if item.id != cleaned.id]
        self.items.append(cleaned)
        while len(self.items) > self.limit:
            del self.items[0]
        self.save()
        return cleaned

    def delete(self, binding_id: str) -> bool:
        kept = [item for item in self.items if item.id != binding_id]
        if len(kept) == len(self.items):
            return False
        self.items = kept
        self.save()
        return True

    def for_source(self, path: str) -> list[PortalBinding]:
        if is_unsafe_portal_path(path):
            return []
        return [item for item in self.items if item.source_path == path]

    def save(self) -> None:
        payload = [_binding_to_json(item) for item in self.items]
        _settings(self._settings).setValue(
            PORTAL_BINDINGS_KEY,
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        )


def new_binding(
    *,
    source_path: str,
    target_path: str,
    source_anchor: str = "",
    source_line: int = 0,
    target_anchor: str = "",
    target_line: int = 0,
    target_scroll: int = 0,
    binding_id: str | None = None,
) -> PortalBinding | None:
    return _clean_binding(
        PortalBinding(
            id=binding_id or uuid.uuid4().hex,
            source_path=source_path,
            source_anchor=source_anchor,
            source_line=source_line,
            target_path=target_path,
            target_anchor=target_anchor,
            target_line=target_line,
            target_scroll=target_scroll,
        )
    )


def load_portal_mode(settings: QSettings | None = None) -> bool:
    raw = _settings(settings).value(PORTAL_MODE_KEY, False)
    return raw is True or str(raw).lower() in {"1", "true"}


def save_portal_mode(enabled: bool, settings: QSettings | None = None) -> None:
    _settings(settings).setValue(PORTAL_MODE_KEY, bool(enabled))


def migrate_portal_bindings(mapping, settings: QSettings | None = None) -> None:
    if not isinstance(mapping, Mapping) or not mapping:
        return
    store = PortalStore(settings)
    changed = False
    migrated: list[PortalBinding] = []
    for item in store.items:
        source = mapping.get(item.source_path, item.source_path)
        target = mapping.get(item.target_path, item.target_path)
        if source != item.source_path or target != item.target_path:
            changed = True
        if (
            not isinstance(source, str)
            or not isinstance(target, str)
            or is_unsafe_portal_path(source)
            or is_unsafe_portal_path(target)
        ):
            changed = True
            continue
        if source != item.source_path or target != item.target_path:
            item = PortalBinding(
                id=item.id,
                source_path=source,
                source_anchor=item.source_anchor,
                source_line=item.source_line,
                target_path=target,
                target_anchor=item.target_anchor,
                target_line=item.target_line,
                target_scroll=item.target_scroll,
            )
        migrated.append(item)
    if changed:
        store.items = migrated
        store.save()


def _binding_matches(
    binding: PortalBinding, path: str, anchor: str, line: int
) -> bool:
    if binding.source_path != path:
        return False
    if binding.source_anchor and anchor and binding.source_anchor == anchor:
        return True
    if binding.source_line > 0 and line > 0 and abs(binding.source_line - line) <= 2:
        return True
    return False


def _resolve_page(
    page: str,
    heading: str,
    current_path: str,
    library_files: list[Path] | None,
    reason: str,
    library_roots=None,
) -> PortalTarget | None:
    raw = (page or "").strip()
    roots = portal_allowed_roots(current_path, library_roots, library_files)
    if not raw or raw.startswith("#"):
        resolved_current = resolved_portal_path(current_path)
        if resolved_current is None or not path_is_within_roots(resolved_current, roots):
            return None
        target_path = str(resolved_current)
        heading = heading or raw.lstrip("#")
    else:
        if is_unsafe_portal_path(raw) or ".." in raw.replace("\\", "/").split("/"):
            return None
        resolved = _resolve_library_path(
            raw, current_path, library_files, roots
        )
        if resolved is None:
            return None
        target_path = str(resolved)
    line = 0
    if heading:
        found = heading_line(_read_if_needed(target_path, None, roots), heading)
        line = found or 0
    return PortalTarget(target_path, heading, line, 0, reason)


def _resolve_library_path(
    raw: str,
    current_path: str,
    library_files: list[Path] | None,
    roots: list[Path],
) -> Path | None:
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = Path(current_path).parent / raw
    accepted = _accept_portal_file(candidate, roots)
    if accepted is not None:
        return accepted
    stem = Path(raw).stem.casefold()
    wanted_name = Path(raw).name.casefold()
    for path in library_files or ():
        accepted = _accept_portal_file(path, roots)
        if accepted is None:
            continue
        if accepted.stem.casefold() == stem or accepted.name.casefold() == wanted_name:
            return accepted
    return None


def _accept_portal_file(path: str | Path, roots: list[Path]) -> Path | None:
    resolved = resolved_portal_path(path)
    if resolved is None or not path_is_within_roots(resolved, roots):
        return None
    if resolved.suffix.lower() not in MARKDOWN_EXTENSIONS:
        return None
    try:
        if not resolved.is_file():
            return None
    except OSError:
        return None
    return resolved


def _split_href(href: str) -> tuple[str, str]:
    value = unquote(href or "").strip()
    if value.startswith("#"):
        return "", value[1:]
    try:
        parts = urlsplit(value)
    except ValueError:
        return value, ""
    if parts.scheme or parts.netloc:
        return "", ""
    return unquote(parts.path), unquote(parts.fragment)


def _definition_line(text: str, pattern: re.Pattern[str], ident: str) -> int | None:
    wanted = ident.casefold()
    for index, line in enumerate(mask_markdown_code(text or "").splitlines(), start=1):
        match = pattern.match(line)
        if match and match.group(1).strip().casefold() == wanted:
            return index
    return None


def _reference_destination(text: str, ident: str) -> str | None:
    wanted = ident.casefold()
    for line in mask_markdown_code(text or "").splitlines():
        match = _REF_DEF_RE.match(line)
        if match and match.group(1).strip().casefold() == wanted:
            return match.group(2).strip()
    return None


def _read_if_needed(path: str, text: str | None, roots: list[Path] | None = None) -> str:
    if isinstance(text, str):
        return text
    resolved = resolved_portal_path(path)
    if resolved is None:
        return ""
    if roots is not None and not path_is_within_roots(resolved, roots):
        return ""
    try:
        if not resolved.is_file():
            return ""
        if resolved.stat().st_size > PORTAL_MAX_FILE_BYTES:
            return ""
        return resolved.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ""


def _settings(settings: QSettings | None) -> QSettings:
    if settings is not None:
        return settings
    return QSettings(SETTINGS_ORG, SETTINGS_APP)


def _json_list(raw) -> list | None:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    if isinstance(raw, str):
        if not raw.strip():
            return None
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return None
    if not isinstance(raw, list):
        return None
    return raw


def _clean_count(value, upper: int = 50_000_000) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 0 or value > upper:
        return None
    return value


def _clean_binding(binding: PortalBinding) -> PortalBinding | None:
    if not isinstance(binding, PortalBinding):
        return None
    source_line = _clean_count(binding.source_line)
    target_line = _clean_count(binding.target_line)
    target_scroll = _clean_count(binding.target_scroll)
    if (
        source_line is None
        or target_line is None
        or target_scroll is None
        or not isinstance(binding.id, str)
        or not binding.id
        or len(binding.id) > 64
        or is_unsafe_portal_path(binding.source_path)
        or is_unsafe_portal_path(binding.target_path)
        or len(binding.source_path) > _MAX_PATH
        or len(binding.target_path) > _MAX_PATH
    ):
        return None
    return PortalBinding(
        id=binding.id,
        source_path=binding.source_path,
        source_anchor=str(binding.source_anchor or "")[:_MAX_ANCHOR],
        source_line=source_line,
        target_path=binding.target_path,
        target_anchor=str(binding.target_anchor or "")[:_MAX_ANCHOR],
        target_line=target_line,
        target_scroll=target_scroll,
    )


def _binding_to_json(binding: PortalBinding) -> dict:
    return {
        "id": binding.id,
        "source_path": binding.source_path,
        "source_anchor": binding.source_anchor,
        "source_line": binding.source_line,
        "target_path": binding.target_path,
        "target_anchor": binding.target_anchor,
        "target_line": binding.target_line,
        "target_scroll": binding.target_scroll,
    }


def _binding_from_json(value) -> PortalBinding | None:
    if not isinstance(value, dict):
        return None
    try:
        binding = PortalBinding(
            id=str(value.get("id") or ""),
            source_path=str(value.get("source_path") or ""),
            source_anchor=str(value.get("source_anchor") or ""),
            source_line=int(value.get("source_line") or 0),
            target_path=str(value.get("target_path") or ""),
            target_anchor=str(value.get("target_anchor") or ""),
            target_line=int(value.get("target_line") or 0),
            target_scroll=int(value.get("target_scroll") or 0),
        )
    except (TypeError, ValueError):
        return None
    return _clean_binding(binding)
