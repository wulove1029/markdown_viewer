"""Reading-page text-to-speech with paragraph and sentence highlighting.

The voice backend is Qt's ``QTextToSpeech`` (shipped in ``PySide6_Addons``,
already installed with PySide6). It is created on the first play request, not
at startup. If the binding, the text-to-speech plugin, or an OS voice is
missing, playback stays disabled and the status bar explains why. No speech
call is allowed to escape as an unhandled exception.

Highlighting runs in the preview page. Readable blocks are stamped with
``data-tts-id``; the current sentence span (when the plain text lines up) or
the whole block gets ``mdv-tts-current`` and is scrolled into view. Stop,
document switch, reload, and window close clear those marks.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QPushButton

from .edit_backend import WYSIWYG_BACKEND
from .i18n import t
from .settings_store import APP as SETTINGS_APP
from .settings_store import ORG as SETTINGS_ORG
from .theme import HIT_TARGET, svg_icon

log = logging.getLogger(__name__)

RATE_SETTING_KEY = "speech_rate"
_MAX_UTTERANCE = 400
_SAFE_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,40}$")
_SKIP_TAGS = frozenset({
    "pre", "script", "style", "svg", "nav", "math", "canvas", "button", "textarea",
})
_SKIP_CLASSES = frozenset({
    "mermaid", "highlight", "md-toc", "frontmatter", "copy-btn",
})
_BLOCK_TAGS = frozenset({
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote",
    "td", "th", "figcaption", "dt", "dd",
})

_FENCE_RE = re.compile(r"^ {0,3}(?P<mark>`{3,}|~{3,})(?P<info>.*)$")
_HEADING_RE = re.compile(r"^ {0,3}#{1,6}\s+(.*)$")
_LIST_RE = re.compile(r"^(\s*)(?:[-*+]|\d+[.)])\s+(.*)$")
_QUOTE_RE = re.compile(r"^ {0,3}>\s?(.*)$")
_THEMATIC_RE = re.compile(r"^ {0,3}(?:(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,})\s*$")
_SETEXT_RE = re.compile(r"^ {0,3}(?:=+|-+)\s*$")
_TABLE_SEP_RE = re.compile(
    r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$"
)
_REF_RE = re.compile(r"^ {0,3}\[[^\]\n]+\]:\s+\S")
_TASK_RE = re.compile(r"^\[(?: |x|X)\]\s+")
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_WIKI_RE = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_CODE_RE = re.compile(r"`+([^`]*)`+")
_MATH_RE = re.compile(r"\$([^$\n]+)\$")
_MARK_RE = re.compile(r"==([^=\n]+)==")
_HTML_RE = re.compile(r"<[^>]+>")
_EMPH_RE = re.compile(r"(\*\*|__|\*|_|~~)")
_ABBREV_RE = re.compile(
    r"\b(?:e\.g|i\.e|Mr|Mrs|Ms|Dr|Prof|Sr|Jr|vs|St|etc|Fig|No)\."
    r"|(?:[A-Z]\.){2,}"
)


class SpeechState(str, Enum):
    IDLE = "idle"
    SPEAKING = "speaking"
    PAUSED = "paused"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class RatePreset:
    key: str
    label_key: str
    qt_rate: float


RATE_PRESETS: tuple[RatePreset, ...] = (
    RatePreset("slow", "speech.rate.slow", -0.35),
    RatePreset("normal", "speech.rate.normal", 0.0),
    RatePreset("fast", "speech.rate.fast", 0.4),
)


@dataclass(frozen=True)
class ReadableBlock:
    id: str
    line: int | None
    text: str


@dataclass(frozen=True)
class SpeechSegment:
    id: str
    block_id: str
    line: int | None
    sentence_index: int
    text: str


@dataclass(frozen=True)
class ProbeResult:
    available: bool
    reason: str
    can_pause: bool = False
    speech: Any = None


def normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def plain_speakable(text: str) -> str:
    """Turn a Markdown fragment into text a voice can read."""
    text = _IMAGE_RE.sub(lambda match: match.group(1), text)
    text = _WIKI_RE.sub(
        lambda match: (match.group(2) or match.group(1)).strip(), text
    )
    text = _LINK_RE.sub(lambda match: match.group(1), text)
    text = _CODE_RE.sub(lambda match: match.group(1), text)
    text = _MATH_RE.sub(lambda match: match.group(1), text)
    text = _MARK_RE.sub(lambda match: match.group(1), text)
    text = _HTML_RE.sub("", text)
    text = _EMPH_RE.sub("", text)
    text = text.replace("\\", "")
    return normalize_space(text)


def _protect_abbreviations(text: str) -> tuple[str, list[str]]:
    saved: list[str] = []

    def hold(match: re.Match[str]) -> str:
        saved.append(match.group(0))
        return f"\ue000{len(saved) - 1}\ue001"

    return _ABBREV_RE.sub(hold, text), saved


def _restore_abbreviations(text: str, saved: list[str]) -> str:
    def put(match: re.Match[str]) -> str:
        index = int(match.group(1))
        return saved[index] if 0 <= index < len(saved) else match.group(0)

    return re.sub(r"\ue000(\d+)\ue001", put, text)


def _is_decimal_dot(text: str, index: int) -> bool:
    before = text[index - 1] if index > 0 else ""
    after = text[index + 1] if index + 1 < len(text) else ""
    return before.isdigit() and after.isdigit()


def _split_long(sentence: str) -> list[str]:
    sentence = sentence.strip()
    if len(sentence) <= _MAX_UTTERANCE:
        return [sentence] if sentence else []
    parts: list[str] = []
    rest = sentence
    while len(rest) > _MAX_UTTERANCE:
        window = rest[:_MAX_UTTERANCE]
        cut = max(window.rfind("，"), window.rfind(", "), window.rfind(" "))
        if cut < _MAX_UTTERANCE // 3:
            cut = _MAX_UTTERANCE
        piece = rest[:cut].strip(" ，,")
        if piece:
            parts.append(piece)
        rest = rest[cut:].strip()
    if rest:
        parts.append(rest)
    return parts


def split_sentences(text: str) -> list[str]:
    """Split *text* into speakable sentences.

    Chinese full stops and English periods end a sentence. Decimal points and
    a short abbreviation list stay inside the sentence. A very long run with
    no stop is packed into smaller utterances so an engine is not handed a
    single huge string.
    """
    cleaned = normalize_space(text)
    if not cleaned:
        return []
    protected, saved = _protect_abbreviations(cleaned)
    sentences: list[str] = []
    start = 0
    index = 0
    length = len(protected)
    while index < length:
        char = protected[index]
        boundary = False
        if char in "。！？!?；;":
            boundary = True
        elif char == "…":
            boundary = True
        elif char == "." and not _is_decimal_dot(protected, index):
            while index + 1 < length and protected[index + 1] == ".":
                index += 1
            nxt = protected[index + 1] if index + 1 < length else ""
            boundary = nxt == "" or nxt.isspace()
        if boundary:
            chunk = _restore_abbreviations(protected[start:index + 1], saved).strip()
            if chunk and not re.fullmatch(r"[\W_]+", chunk, flags=re.UNICODE):
                sentences.extend(_split_long(chunk))
            start = index + 1
        index += 1
    tail = _restore_abbreviations(protected[start:], saved).strip()
    if tail and not re.fullmatch(r"[\W_]+", tail, flags=re.UNICODE):
        sentences.extend(_split_long(tail))
    return sentences


def _parse_line(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
        return int(value.strip())
    return None


def _new_block(blocks: list[ReadableBlock], line: int, text: str) -> None:
    spoken = plain_speakable(text)
    spoken = _TASK_RE.sub("", spoken).strip()
    if not spoken:
        return
    blocks.append(ReadableBlock(f"b{len(blocks)}", line, spoken))


def _starts_special(line: str) -> bool:
    if not line.strip():
        return True
    if (
        _FENCE_RE.match(line)
        or _HEADING_RE.match(line)
        or _LIST_RE.match(line)
        or _QUOTE_RE.match(line)
        or _THEMATIC_RE.match(line)
        or _SETEXT_RE.match(line)
        or _REF_RE.match(line)
        or line.strip() == "$$"
        or "<!--" in line
    ):
        return True
    return False


def _skip_fence(lines: list[str], index: int) -> int:
    match = _FENCE_RE.match(lines[index])
    if match is None:
        return index + 1
    mark = match.group("mark")
    index += 1
    while index < len(lines):
        close = _FENCE_RE.match(lines[index])
        if (
            close is not None
            and close.group("mark")[0] == mark[0]
            and len(close.group("mark")) >= len(mark)
            and not close.group("info").strip()
        ):
            return index + 1
        index += 1
    return index


def _skip_math(lines: list[str], index: int) -> int:
    index += 1
    while index < len(lines) and lines[index].strip() != "$$":
        index += 1
    return min(index + 1, len(lines))


def _skip_comment(lines: list[str], index: int) -> int:
    if "-->" in lines[index]:
        return index + 1
    index += 1
    while index < len(lines) and "-->" not in lines[index]:
        index += 1
    return min(index + 1, len(lines))


def _table_cells(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _is_table_row(line: str) -> bool:
    stripped = line.strip()
    return "|" in stripped and bool(stripped.replace("|", "").strip())


def blocks_from_markdown(text: str) -> list[ReadableBlock]:
    """Readable blocks in source order, skipping code, math, and front matter.

    ``line`` is the 0-based source line of the block, matching the preview's
    ``data-src-start`` for top-level blocks.
    """
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.split("\n")
    index = 0
    if lines and lines[0].strip() == "---":
        index = 1
        while index < len(lines) and lines[index].strip() not in {"---", "..."}:
            index += 1
        index = min(index + 1, len(lines))
    blocks: list[ReadableBlock] = []
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        if _FENCE_RE.match(line):
            index = _skip_fence(lines, index)
            continue
        if line.strip() == "$$":
            index = _skip_math(lines, index)
            continue
        if "<!--" in line:
            index = _skip_comment(lines, index)
            continue
        if _THEMATIC_RE.match(line) or _SETEXT_RE.match(line) or _REF_RE.match(line):
            index += 1
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            _new_block(blocks, index, heading.group(1))
            index += 1
            continue
        if _is_table_row(line) and index + 1 < len(lines) and _TABLE_SEP_RE.match(lines[index + 1]):
            start = index
            rows = [_table_cells(line)]
            index += 2
            while index < len(lines) and _is_table_row(lines[index]):
                rows.append(_table_cells(lines[index]))
                index += 1
            for cells in rows:
                _new_block(blocks, start, " ".join(cells))
            continue
        listed = _LIST_RE.match(line)
        if listed:
            indent = len(listed.group(1).replace("\t", "    "))
            body = [listed.group(2)]
            start = index
            index += 1
            while index < len(lines) and lines[index].strip():
                if _FENCE_RE.match(lines[index]) or _HEADING_RE.match(lines[index]):
                    break
                cont = _LIST_RE.match(lines[index])
                if cont and len(cont.group(1).replace("\t", "    ")) <= indent:
                    break
                body.append(lines[index].strip())
                index += 1
            _new_block(blocks, start, " ".join(body))
            continue
        quoted = _QUOTE_RE.match(line)
        if quoted:
            start = index
            parts = []
            while index < len(lines):
                item = _QUOTE_RE.match(lines[index])
                if item is None:
                    break
                parts.append(re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", item.group(1)))
                index += 1
            _new_block(blocks, start, " ".join(parts))
            continue
        if line.startswith("    ") or line.startswith("\t"):
            index += 1
            while index < len(lines) and (
                lines[index].startswith("    ") or lines[index].startswith("\t")
            ):
                index += 1
            continue
        start = index
        body = [line.strip()]
        index += 1
        while index < len(lines) and not _starts_special(lines[index]):
            body.append(lines[index].strip())
            index += 1
        _new_block(blocks, start, " ".join(body))
    return blocks


class _HTMLSpeech(HTMLParser):
    """Collect the same readable blocks the preview script looks for."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[ReadableBlock] = []
        self._stack: list[dict[str, Any]] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {key.lower(): (value or "") for key, value in attrs}
        classes = set(attr.get("class", "").split())
        tag = tag.lower()
        skip_here = tag in _SKIP_TAGS or bool(classes & _SKIP_CLASSES)
        block_id = attr.get("data-tts-id", "")
        frame: dict[str, Any] = {
            "tag": tag,
            "skip": skip_here or self._skip > 0,
            "block": tag in _BLOCK_TAGS and not skip_here and self._skip == 0,
            "text": [],
            "children": 0,
            "line": _parse_line(attr.get("data-src-start")),
            "id": block_id if _SAFE_ID.match(block_id or "") else "",
            "opened_skip": skip_here,
        }
        if skip_here:
            self._skip += 1
        self._stack.append(frame)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        frame: dict[str, Any] | None = None
        while self._stack:
            frame = self._stack.pop()
            if frame.get("opened_skip"):
                self._skip = max(0, self._skip - 1)
            if frame["tag"] == tag:
                break
            frame = None
        if frame is None or not frame["block"] or frame["skip"] or frame["children"]:
            return
        text = normalize_space("".join(frame["text"]))
        if not text:
            return
        block_id = frame["id"] or f"b{len(self.blocks)}"
        self.blocks.append(ReadableBlock(block_id, frame["line"], text))
        for parent in reversed(self._stack):
            if parent["block"]:
                parent["children"] += 1
                break

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        for frame in reversed(self._stack):
            if frame["block"] and not frame["skip"]:
                frame["text"].append(data)
                break


def segments_from_blocks(blocks: list[ReadableBlock]) -> list[SpeechSegment]:
    segments: list[SpeechSegment] = []
    for block in blocks:
        for index, sentence in enumerate(split_sentences(block.text)):
            segments.append(
                SpeechSegment(
                    id=f"{block.id}s{index}",
                    block_id=block.id,
                    line=block.line,
                    sentence_index=index,
                    text=sentence,
                )
            )
    return segments


def segments_from_markdown(text: str) -> list[SpeechSegment]:
    return segments_from_blocks(blocks_from_markdown(text))


def segments_from_html(html: str) -> list[SpeechSegment]:
    parser = _HTMLSpeech()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        log.debug("Could not read speakable HTML", exc_info=True)
        return []
    return segments_from_blocks(parser.blocks)


def parse_blocks_payload(value: Any) -> list[ReadableBlock]:
    """Accept the JSON array returned by the preview prepare script."""
    if not isinstance(value, str) or not value.strip():
        return []
    try:
        data = json.loads(value)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    blocks: list[ReadableBlock] = []
    for index, item in enumerate(data):
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if not isinstance(text, str):
            continue
        spoken = normalize_space(text)
        if not spoken:
            continue
        raw_id = item.get("id")
        block_id = raw_id if isinstance(raw_id, str) and _SAFE_ID.match(raw_id) else f"b{index}"
        blocks.append(ReadableBlock(block_id, _parse_line(item.get("line")), spoken))
    return blocks


# Installed into every script call so a reloaded page does not depend on a
# previous ``window`` global. Skip selectors match ``_SKIP_TAGS`` / ``_SKIP_CLASSES``.
_TTS_RUNTIME_JS = """
function mdvSkip(el) {
  if (!el || !el.closest) return true;
  return !!el.closest(
    'pre, code, script, style, svg, nav, math, canvas, button, textarea,' +
    ' .mermaid, .highlight, .md-toc, .frontmatter, .copy-btn'
  );
}
function mdvEnsureStyle() {
  if (document.getElementById('mdv-tts-style')) return;
  var style = document.createElement('style');
  style.id = 'mdv-tts-style';
  style.textContent = '.mdv-tts-current{background:rgba(250,204,21,.38);' +
    'border-radius:4px;box-shadow:inset 3px 0 0 #d4a017;scroll-margin:72px;}' +
    '.theme-dark .mdv-tts-current{background:rgba(250,204,21,.28);' +
    'box-shadow:inset 3px 0 0 #f5d76e;}';
  (document.head || document.documentElement).appendChild(style);
}
function mdvClearClass() {
  var nodes = document.querySelectorAll('.mdv-tts-current');
  for (var i = 0; i < nodes.length; i++) nodes[i].classList.remove('mdv-tts-current');
}
function mdvUnwrap() {
  mdvClearClass();
  var marks = document.querySelectorAll('[data-tts-sentence]');
  for (var i = marks.length - 1; i >= 0; i--) {
    var mark = marks[i];
    var parent = mark.parentNode;
    if (!parent) continue;
    while (mark.firstChild) parent.insertBefore(mark.firstChild, mark);
    parent.removeChild(mark);
    if (parent.normalize) parent.normalize();
  }
  var stamped = document.querySelectorAll('[data-tts-id]');
  for (var j = 0; j < stamped.length; j++) stamped[j].removeAttribute('data-tts-id');
}
function mdvPrepare() {
  mdvUnwrap();
  var root = document.querySelector('article') || document.body;
  if (!root) return '[]';
  var selector = 'p, h1, h2, h3, h4, h5, h6, li, blockquote, td, th, figcaption, dt, dd';
  var nodes = root.querySelectorAll(selector);
  var out = [];
  var seen = {};
  for (var i = 0; i < nodes.length; i++) {
    var block = nodes[i];
    if (mdvSkip(block)) continue;
    var tag = block.tagName;
    if ((tag === 'LI' || tag === 'BLOCKQUOTE') &&
        block.querySelector('p, li, blockquote, td')) continue;
    var text = (block.innerText || '').replace(/\\s+/g, ' ').trim();
    if (!text) continue;
    var line = block.getAttribute('data-src-start');
    if (line === null) {
      var owner = block.closest('[data-src-start]');
      line = owner ? owner.getAttribute('data-src-start') : '';
    }
    var key = (line || '') + '\\n' + text;
    if (seen[key]) continue;
    seen[key] = 1;
    var id = 'b' + out.length;
    block.setAttribute('data-tts-id', id);
    out.push({id: id, line: line || '', text: text});
  }
  return JSON.stringify(out);
}
function mdvHighlight(id, sentence, line) {
  mdvEnsureStyle();
  mdvClearClass();
  var el = null;
  if (id) el = document.querySelector('[data-tts-id=\"' + id + '\"]');
  if (!el && line !== null && line !== undefined && line !== '') {
    var candidates = document.querySelectorAll('[data-src-start=\"' + String(line) + '\"]');
    for (var i = 0; i < candidates.length; i++) {
      if (!mdvSkip(candidates[i])) { el = candidates[i]; break; }
    }
  }
  if (!el) return false;
  var target = el;
  if (sentence !== null && sentence !== undefined && sentence !== '') {
    var mark = el.querySelector('[data-tts-sentence=\"' + String(sentence) + '\"]');
    if (mark) target = mark;
  }
  target.classList.add('mdv-tts-current');
  var rect = target.getBoundingClientRect();
  var vh = window.innerHeight || document.documentElement.clientHeight || 0;
  if (rect.top < 64 || rect.bottom > vh - 48) {
    try { target.scrollIntoView({block: 'center', inline: 'nearest'}); }
    catch (err) { target.scrollIntoView(true); }
  }
  return true;
}
function mdvLocate(nodes, rawIndex) {
  for (var i = 0; i < nodes.length; i++) {
    var item = nodes[i];
    var end = item.start + item.node.nodeValue.length;
    if (rawIndex < end || i === nodes.length - 1) {
      var offset = rawIndex - item.start;
      if (offset < 0) offset = 0;
      if (offset > item.node.nodeValue.length) offset = item.node.nodeValue.length;
      return {node: item.node, offset: offset};
    }
  }
  return null;
}
function mdvMark(id, sentences) {
  if (!id || !sentences || !sentences.length) return false;
  var block = document.querySelector('[data-tts-id=\"' + id + '\"]');
  if (!block || mdvSkip(block) || block.querySelector('[data-tts-sentence]')) return false;
  var walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT, null);
  var nodes = [];
  var raw = '';
  var node;
  while ((node = walker.nextNode())) {
    var parent = node.parentElement;
    if (parent && parent !== block && parent.closest('code, pre, script, style, .copy-btn')) {
      continue;
    }
    nodes.push({node: node, start: raw.length});
    raw += node.nodeValue || '';
  }
  var chars = [];
  var i = 0;
  var started = false;
  while (i < raw.length) {
    if (/\\s/.test(raw.charAt(i))) {
      var spaceAt = i;
      while (i < raw.length && /\\s/.test(raw.charAt(i))) i++;
      if (started && i < raw.length) chars.push({raw: spaceAt});
      continue;
    }
    started = true;
    chars.push({raw: i});
    i++;
  }
  var norm = (block.innerText || '').replace(/\\s+/g, ' ').trim();
  var joined = sentences.join(' ').replace(/\\s+/g, ' ').trim();
  if (!chars.length || norm !== joined) return false;
  var cursor = 0;
  for (var s = 0; s < sentences.length; s++) {
    var piece = String(sentences[s]).replace(/\\s+/g, ' ').trim();
    if (!piece) continue;
    var at = norm.indexOf(piece, cursor);
    if (at < 0) return false;
    var rawStart = chars[at].raw;
    var last = Math.min(norm.length, at + piece.length) - 1;
    var rawEnd = chars[last].raw + 1;
    cursor = at + piece.length;
    var range = document.createRange();
    var startAt = mdvLocate(nodes, rawStart);
    var endAt = mdvLocate(nodes, rawEnd);
    if (!startAt || !endAt) continue;
    range.setStart(startAt.node, startAt.offset);
    range.setEnd(endAt.node, endAt.offset);
    var span = document.createElement('span');
    span.setAttribute('data-tts-sentence', String(s));
    try { range.surroundContents(span); }
    catch (err) { return false; }
  }
  return true;
}
function mdvMarkPlan(plan) {
  if (!plan || !plan.length) return false;
  var ok = false;
  for (var i = 0; i < plan.length; i++) {
    var item = plan[i];
    if (item && mdvMark(item.id, item.sentences)) ok = true;
  }
  return ok;
}
"""


def _invoke(body: str) -> str:
    return "(function(){\n" + _TTS_RUNTIME_JS + "\n" + body + "\n})()"


def prepare_script() -> str:
    return _invoke("return mdvPrepare();")


def clear_script() -> str:
    return _invoke("mdvUnwrap(); return true;")


def highlight_script(segment: SpeechSegment) -> str:
    if not _SAFE_ID.match(segment.block_id):
        return _invoke("return false;")
    line = "null" if segment.line is None else str(int(segment.line))
    sentence = str(int(segment.sentence_index))
    block_id = json.dumps(segment.block_id)
    return _invoke(f"return mdvHighlight({block_id}, {sentence}, {line});")


def mark_script(segments: list[SpeechSegment]) -> str:
    grouped: dict[str, list[str]] = {}
    order: list[str] = []
    for segment in segments:
        if not _SAFE_ID.match(segment.block_id):
            continue
        if segment.block_id not in grouped:
            order.append(segment.block_id)
            grouped[segment.block_id] = []
        grouped[segment.block_id].append(segment.text)
    plan = [{"id": block_id, "sentences": grouped[block_id]} for block_id in order]
    payload = json.dumps(plan, ensure_ascii=False)
    return _invoke(f"return mdvMarkPlan({payload});")


class SpeechPlayback:
    """Play, pause, resume, and stop without touching Qt or the web view."""

    def __init__(
        self,
        backend: Any,
        *,
        on_highlight: Callable[[SpeechSegment], None] | None = None,
        on_clear: Callable[[], None] | None = None,
        on_idle: Callable[[], None] | None = None,
    ) -> None:
        self.backend = backend
        self.on_highlight = on_highlight
        self.on_clear = on_clear
        self.on_idle = on_idle
        self.state = (
            SpeechState.IDLE if getattr(backend, "available", False) else SpeechState.UNAVAILABLE
        )
        self.segments: list[SpeechSegment] = []
        self.index = 0
        self.generation = 0
        self.rate_index = 1
        self._in_callback = False
        self._pending_finish = False

    @property
    def current(self) -> SpeechSegment | None:
        if 0 <= self.index < len(self.segments):
            return self.segments[self.index]
        return None

    def play(self, segments: list[SpeechSegment]) -> str:
        if not getattr(self.backend, "available", False):
            self.state = SpeechState.UNAVAILABLE
            return "unavailable"
        if not segments:
            self.stop()
            return "empty"
        self.generation += 1
        self.segments = list(segments)
        self.index = 0
        self.state = SpeechState.SPEAKING
        self._speak_current()
        return self.state.value

    def pause(self) -> str:
        if self.state is not SpeechState.SPEAKING:
            return self.state.value
        self.state = SpeechState.PAUSED
        try:
            self.backend.pause()
        except Exception:
            log.debug("Pausing speech failed", exc_info=True)
            try:
                self.backend.stop()
            except Exception:
                log.debug("Stopping speech after a failed pause failed", exc_info=True)
        return self.state.value

    def resume(self) -> str:
        if self.state is not SpeechState.PAUSED:
            return self.state.value
        self.state = SpeechState.SPEAKING
        accepted = bool(getattr(self.backend, "pause_accepted", False))
        if getattr(self.backend, "can_pause", False) and accepted:
            try:
                self.backend.resume()
                return self.state.value
            except Exception:
                log.debug("Resuming speech failed; replaying the sentence", exc_info=True)
        self._speak_current()
        return self.state.value

    def stop(self) -> str:
        self.generation += 1
        self.segments = []
        self.index = 0
        self._pending_finish = False
        try:
            self.backend.stop()
        except Exception:
            log.debug("Stopping speech failed", exc_info=True)
        if self.on_clear is not None:
            try:
                self.on_clear()
            except Exception:
                log.debug("Clearing speech highlight failed", exc_info=True)
        self.state = (
            SpeechState.IDLE if getattr(self.backend, "available", False)
            else SpeechState.UNAVAILABLE
        )
        return self.state.value

    def cycle_rate(self) -> RatePreset:
        self.rate_index = (self.rate_index + 1) % len(RATE_PRESETS)
        preset = RATE_PRESETS[self.rate_index]
        try:
            self.backend.set_rate(preset.qt_rate)
        except Exception:
            log.debug("Changing speech rate failed", exc_info=True)
        return preset

    def set_rate_index(self, index: int) -> RatePreset:
        self.rate_index = index % len(RATE_PRESETS)
        preset = RATE_PRESETS[self.rate_index]
        try:
            self.backend.set_rate(preset.qt_rate)
        except Exception:
            log.debug("Applying speech rate failed", exc_info=True)
        return preset

    def notify_finished(self) -> None:
        generation = self.generation
        if self._in_callback:
            self._pending_finish = True
            return
        self._on_finished(generation)

    def notify_error(self) -> None:
        self.notify_finished()

    def _speak_current(self) -> None:
        while self.state is SpeechState.SPEAKING:
            segment = self.current
            if segment is None:
                return
            generation = self.generation
            self.backend.on_finished = lambda gen=generation: self._on_finished(gen)
            self.backend.on_error = lambda gen=generation: self._on_finished(gen)
            try:
                self.backend.set_rate(RATE_PRESETS[self.rate_index].qt_rate)
            except Exception:
                log.debug("Applying speech rate before speak failed", exc_info=True)
            try:
                self.backend.say(segment.text)
            except Exception:
                log.debug("Speaking a sentence failed", exc_info=True)
                self.index += 1
                if self.index >= len(self.segments):
                    self.stop()
                    if self.on_idle is not None:
                        self.on_idle()
                    return
                continue
            if self.on_highlight is not None:
                try:
                    self.on_highlight(segment)
                except Exception:
                    log.debug("Highlighting the current sentence failed", exc_info=True)
            return

    def _on_finished(self, generation: int) -> None:
        if generation != self.generation or self.state is not SpeechState.SPEAKING:
            return
        if self._in_callback:
            self._pending_finish = True
            return
        self._in_callback = True
        try:
            self.index += 1
            if self.index >= len(self.segments):
                self.stop()
                if self.on_idle is not None:
                    self.on_idle()
                return
            self._speak_current()
        finally:
            self._in_callback = False
            if self._pending_finish:
                self._pending_finish = False
                self._on_finished(self.generation)


def _enum_name(value: Any) -> str:
    name = getattr(value, "name", None)
    if isinstance(name, str) and name:
        return name.split(".")[-1]
    text = str(value)
    return text.rsplit(".", 1)[-1]


def _supports_pause(speech: Any) -> bool:
    try:
        flags = speech.engineCapabilities()
    except Exception:
        return False
    capability = getattr(type(speech), "Capability", None)
    pause = getattr(capability, "PauseResume", None) if capability is not None else None
    if pause is None:
        return False
    try:
        return bool(flags & pause)
    except Exception:
        try:
            return pause in flags
        except Exception:
            return False


def _prefer_chinese(speech: Any) -> None:
    try:
        from PySide6.QtCore import QLocale
    except Exception:
        return
    try:
        locales = list(speech.availableLocales() or [])
    except Exception:
        return
    chinese = QLocale.Language.Chinese
    taiwan = getattr(getattr(QLocale, "Country", QLocale), "Taiwan", None)
    territory = getattr(QLocale, "Territory", None)
    if territory is not None:
        taiwan = getattr(territory, "Taiwan", taiwan)
    chosen = None
    for locale in locales:
        try:
            if locale.language() != chinese:
                continue
        except Exception:
            continue
        chosen = locale
        try:
            region = locale.territory() if hasattr(locale, "territory") else locale.country()
        except Exception:
            region = None
        if taiwan is not None and region == taiwan:
            break
    if chosen is None:
        return
    try:
        speech.setLocale(chosen)
    except Exception:
        log.debug("Could not select a Chinese voice", exc_info=True)


def load_texttospeech_type() -> Any:
    from PySide6.QtTextToSpeech import QTextToSpeech

    return QTextToSpeech


def probe_speech(
    factory: Any | None = None,
    parent: Any = None,
    *,
    construct: bool = True,
) -> ProbeResult:
    """Inspect Qt text-to-speech. Never raises.

    *construct* is false when the caller only wants to know whether any engine
    name is advertised. Creating the engine is still wrapped: a missing plugin
    or a headless machine becomes ``available=False``.
    """
    if factory is None:
        try:
            factory = load_texttospeech_type()
        except Exception as exc:
            return ProbeResult(False, f"import-failed: {exc}")
    try:
        engines = list(factory.availableEngines() or [])
    except Exception as exc:
        return ProbeResult(False, f"engines-failed: {exc}")
    if not engines:
        return ProbeResult(False, "no-engine")
    if not construct:
        return ProbeResult(False, "not-constructed")
    try:
        speech = factory(parent) if parent is not None else factory()
    except Exception as exc:
        return ProbeResult(False, f"create-failed: {exc}")
    try:
        state_name = _enum_name(speech.state())
        error_name = _enum_name(speech.error()) if hasattr(speech, "error") else "NoError"
    except Exception as exc:
        _dispose_speech(speech)
        return ProbeResult(False, f"state-failed: {exc}")
    if state_name == "Error" or error_name not in {"NoError", ""}:
        reason = "engine-error"
        try:
            reason = speech.errorString() or reason
        except Exception:
            pass
        _dispose_speech(speech)
        return ProbeResult(False, reason)
    _prefer_chinese(speech)
    return ProbeResult(True, "ok", can_pause=_supports_pause(speech), speech=speech)


def _dispose_speech(speech: Any) -> None:
    try:
        speech.deleteLater()
    except Exception:
        pass


class _DeadBackend:
    available = False
    can_pause = False
    pause_accepted = False

    def __init__(self, reason: str) -> None:
        self.reason = reason
        self.on_finished: Callable[[], None] | None = None
        self.on_error: Callable[[], None] | None = None

    def say(self, _text: str) -> None:
        raise RuntimeError(self.reason or "unavailable")

    def pause(self) -> None:
        return None

    def resume(self) -> None:
        return None

    def stop(self) -> None:
        return None

    def set_rate(self, _rate: float) -> None:
        return None


class QtSpeechBackend:
    """QTextToSpeech adapter. Construction probes the OS and does not raise."""

    def __init__(self, parent: Any = None) -> None:
        self.on_finished: Callable[[], None] | None = None
        self.on_error: Callable[[], None] | None = None
        self._utterance = False
        self.pause_accepted = False
        result = probe_speech(parent=parent)
        self.available = result.available
        self.can_pause = result.can_pause
        self.reason = result.reason
        self._speech = result.speech
        if self._speech is None:
            return
        try:
            self._speech.stateChanged.connect(self._on_state)
        except Exception as exc:
            self.available = False
            self.reason = f"signals-failed: {exc}"
            _dispose_speech(self._speech)
            self._speech = None
            return
        signal = getattr(self._speech, "errorOccurred", None)
        if signal is not None:
            try:
                signal.connect(self._on_engine_error)
            except Exception:
                log.debug("Could not subscribe to speech errors", exc_info=True)

    def say(self, text: str) -> None:
        if self._speech is None or not self.available:
            raise RuntimeError(self.reason or "unavailable")
        self._utterance = True
        self.pause_accepted = False
        self._speech.say(text)

    def pause(self) -> None:
        self.pause_accepted = False
        if self._speech is None:
            return
        if not self.can_pause:
            self.stop()
            return
        try:
            self._speech.pause()
        except Exception:
            self.can_pause = False
            self.stop()

    def resume(self) -> None:
        if self._speech is None:
            raise RuntimeError(self.reason or "unavailable")
        self._speech.resume()

    def stop(self) -> None:
        self._utterance = False
        self.pause_accepted = False
        if self._speech is None:
            return
        try:
            self._speech.stop()
        except Exception:
            log.debug("QTextToSpeech.stop failed", exc_info=True)

    def set_rate(self, rate: float) -> None:
        if self._speech is None:
            return
        try:
            value = float(rate)
        except (TypeError, ValueError):
            return
        if value != value:
            return
        try:
            self._speech.setRate(max(-1.0, min(1.0, value)))
        except Exception:
            log.debug("QTextToSpeech.setRate failed", exc_info=True)

    def _on_state(self, state: Any) -> None:
        name = _enum_name(state)
        if name == "Paused":
            self.pause_accepted = True
            return
        if name == "Ready" and self._utterance:
            self._utterance = False
            callback = self.on_finished
            if callback is not None:
                try:
                    callback()
                except Exception:
                    log.debug("Speech finished handler failed", exc_info=True)

    def _on_engine_error(self, *_args: Any) -> None:
        if not self._utterance:
            return
        self._utterance = False
        callback = self.on_error or self.on_finished
        if callback is not None:
            try:
                callback()
            except Exception:
                log.debug("Speech error handler failed", exc_info=True)


def rate_index_for(key: Any) -> int:
    text = str(key or "").strip().lower()
    for index, preset in enumerate(RATE_PRESETS):
        if preset.key == text:
            return index
    return 1


class SpeechReader:
    """Toolbar and menu controller for one main window."""

    def __init__(self, window: Any) -> None:
        self.window = window
        self._backend: Any = None
        self._playback: SpeechPlayback | None = None
        self._generation = 0
        self._rate_index = self._load_rate_index()
        self._syncing = False
        self.last_status = ""
        theme = window._theme
        self.play_button = self._button(
            "play", t("speech.play"), self.toggle, "speechPlayButton", theme.text_muted
        )
        self.stop_button = self._button(
            "square", t("speech.stop"), self.stop, "speechStopButton", theme.text_muted
        )
        self.rate_button = self._button(
            "gauge",
            t("speech.rate.tip", name=t(RATE_PRESETS[self._rate_index].label_key)),
            self.cycle_rate,
            "speechRateButton",
            theme.text_muted,
        )
        signal = getattr(getattr(window, "_renderer", None), "content_ready", None)
        connect = getattr(signal, "connect", None)
        if callable(connect):
            connect(self._on_content_ready)
        self._bound: tuple[str, int] | None = None
        self.sync_appearance()

    def _button(
        self, icon: str, tip: str, callback: Callable[..., Any], name: str, color: str
    ) -> QPushButton:
        button = QPushButton(self.window)
        button.setObjectName(name)
        button.setProperty("iconName", icon)
        button.setFixedSize(HIT_TARGET, HIT_TARGET)
        button.setIconSize(QSize(20, 20))
        button.setIcon(svg_icon(icon, color, 20))
        button.setToolTip(tip)
        button.setAccessibleName(tip)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(callback)
        return button

    @property
    def state(self) -> SpeechState:
        if self._playback is None:
            return SpeechState.IDLE
        return self._playback.state

    def controls_enabled(self) -> bool:
        window = self.window
        if getattr(window, "_current_kind", "") != "markdown":
            return False
        if getattr(window, "_current_file", None) is None:
            return False
        if getattr(window, "_edit_mode", False) and (
            getattr(window, "_active_edit_backend", "") == WYSIWYG_BACKEND
        ):
            return False
        return True

    def toggle(self) -> None:
        if not self.controls_enabled():
            self._notify(self._disabled_message())
            self.sync_appearance()
            return
        if self.state is SpeechState.SPEAKING:
            self.pause()
            return
        if self.state is SpeechState.PAUSED:
            self.resume()
            return
        self.play()

    def play(self) -> None:
        if not self.controls_enabled():
            self._notify(self._disabled_message())
            self.sync_appearance()
            return
        backend = self._ensure_backend()
        if backend is None or not getattr(backend, "available", False):
            self._notify(t("speech.unavailable"))
            self.sync_appearance()
            return
        self._generation += 1
        generation = self._generation
        self._bound = self._document_token()

        def deliver(value: Any, gen: int = generation) -> None:
            self._on_blocks(gen, value)

        self._run_js(prepare_script(), deliver)

    def pause(self) -> None:
        if self._playback is not None:
            self._playback.pause()
        self.sync_appearance()

    def resume(self) -> None:
        if self._playback is not None:
            self._playback.resume()
        self.sync_appearance()

    def stop(self) -> None:
        self.interrupt(reason="stop")

    def cycle_rate(self) -> RatePreset:
        self._rate_index = (self._rate_index + 1) % len(RATE_PRESETS)
        preset = RATE_PRESETS[self._rate_index]
        self._save_rate(preset.key)
        backend = self._backend
        if backend is not None and getattr(backend, "available", False):
            try:
                backend.set_rate(preset.qt_rate)
            except Exception:
                log.debug("Changing speech rate failed", exc_info=True)
        if self._playback is not None:
            self._playback.rate_index = self._rate_index
        self._notify(t("speech.rate", name=t(preset.label_key)))
        self.sync_appearance()
        return preset

    def interrupt(self, reason: str = "") -> None:
        self._generation += 1
        self._bound = None
        if self._playback is not None and self._playback.state in {
            SpeechState.SPEAKING, SpeechState.PAUSED,
        }:
            self._playback.stop()
        else:
            self._clear_highlight()
            if self._backend is not None:
                try:
                    self._backend.stop()
                except Exception:
                    log.debug("Stopping speech during %s failed", reason, exc_info=True)
        self.sync_appearance()

    def shutdown(self) -> None:
        self.interrupt(reason="close")

    def use_backend(self, backend: Any) -> None:
        """Tests inject a voice double. Does not touch Qt text-to-speech."""
        self._backend = backend
        self._playback = SpeechPlayback(
            backend,
            on_highlight=self._highlight,
            on_clear=self._clear_highlight,
            on_idle=self._on_idle,
        )
        self._playback.rate_index = self._rate_index
        try:
            backend.set_rate(RATE_PRESETS[self._rate_index].qt_rate)
        except Exception:
            log.debug("Applying the saved speech rate failed", exc_info=True)
        self.sync_appearance()

    def sync_appearance(self) -> None:
        if self._syncing:
            return
        self._syncing = True
        try:
            if not self.controls_enabled() and self.state in {
                SpeechState.SPEAKING, SpeechState.PAUSED,
            }:
                self._syncing = False
                self.interrupt(reason="mode")
                return
            self._paint()
        finally:
            self._syncing = False

    def _paint(self) -> None:
        window = self.window
        theme = window._theme
        enabled = self.controls_enabled()
        speaking = self.state is SpeechState.SPEAKING
        paused = self.state is SpeechState.PAUSED
        color = theme.accent if speaking or paused else theme.text_muted
        if not enabled:
            color = theme.text_subtle
        if speaking:
            icon, tip = "pause", t("speech.pause")
        elif paused:
            icon, tip = "play", t("speech.resume")
        else:
            icon, tip = "play", t("speech.play")
        self.play_button.setProperty("iconName", icon)
        self.play_button.setIcon(svg_icon(icon, color, 20))
        self.play_button.setToolTip(tip)
        self.play_button.setAccessibleName(tip)
        self.play_button.setEnabled(enabled)
        self.stop_button.setEnabled(enabled and (speaking or paused))
        self.stop_button.setIcon(svg_icon("square", color if enabled else theme.text_subtle, 20))
        rate_name = t(RATE_PRESETS[self._rate_index].label_key)
        rate_tip = t("speech.rate.tip", name=rate_name)
        self.rate_button.setToolTip(rate_tip)
        self.rate_button.setAccessibleName(rate_tip)
        self.rate_button.setEnabled(enabled)
        self.rate_button.setIcon(
            svg_icon("gauge", theme.text_muted if enabled else theme.text_subtle, 20)
        )
        hint = ""
        try:
            from .shortcuts import shortcut_by_id

            hint = shortcut_by_id("speech.rate").menu_hint
        except Exception:
            hint = ""
        rate_action = getattr(window, "_speech_rate_action", None)
        if rate_action is not None:
            text = t("speech.menu.rate")
            rate_action.setText(f"{text}\t{hint}" if hint else text)
            rate_action.setEnabled(enabled)
        for attr in ("_speech_toggle_action", "_speech_stop_action"):
            action = getattr(window, attr, None)
            if action is not None:
                action.setEnabled(enabled if attr != "_speech_stop_action" else enabled and (
                    speaking or paused
                ))

    def _ensure_backend(self) -> Any:
        if self._backend is not None:
            return self._backend
        backend: Any
        try:
            backend = QtSpeechBackend(self.window)
        except Exception as exc:
            log.warning("Text-to-speech probe failed", exc_info=True)
            backend = _DeadBackend(f"probe-failed: {exc}")
        self.use_backend(backend)
        if not backend.available:
            log.info("Text-to-speech unavailable: %s", getattr(backend, "reason", ""))
        return backend

    def _on_blocks(self, generation: int, value: Any) -> None:
        if generation != self._generation:
            return
        blocks = parse_blocks_payload(value)
        if not blocks:
            blocks = blocks_from_markdown(self._current_markdown())
        segments = segments_from_blocks(blocks)
        if not segments:
            self._notify(t("speech.empty"))
            self.sync_appearance()
            return
        playback = self._playback
        if playback is None:
            return
        if self._highlight_allowed():
            self._run_js(mark_script(segments))
        playback.play(segments)
        self.sync_appearance()

    def _highlight(self, segment: SpeechSegment) -> None:
        if self._highlight_allowed():
            self._run_js(highlight_script(segment))

    def _clear_highlight(self) -> None:
        self._run_js(clear_script())

    def _on_idle(self) -> None:
        self._notify(t("speech.finished"))
        self.sync_appearance()

    def _highlight_allowed(self) -> bool:
        window = self.window
        if not self.controls_enabled():
            return False
        try:
            from . import view_mode
        except Exception:
            return True
        if getattr(window, "_edit_mode", False):
            return getattr(window, "_view_mode", "") == view_mode.SPLIT
        return True

    def _document_token(self) -> tuple[str, int]:
        window = self.window
        path = getattr(window, "_current_file", None)
        renderer = getattr(window, "_renderer", None)
        generation = getattr(renderer, "_render_generation", 0) or 0
        try:
            generation = int(generation)
        except (TypeError, ValueError):
            generation = 0
        return (str(path) if path is not None else "", generation)

    def _on_content_ready(self, generation: int, path: str, _ok: bool) -> None:
        if self.state not in {SpeechState.SPEAKING, SpeechState.PAUSED}:
            return
        if self._bound is None:
            return
        try:
            token = (str(path), int(generation))
        except (TypeError, ValueError):
            token = ("", 0)
        if token != self._bound:
            self.interrupt(reason="content")

    def _current_markdown(self) -> str:
        window = self.window
        path_key = getattr(window, "_active_path", None)
        state: dict[str, Any] = {}
        tab_state = getattr(window, "_tab_state", None)
        if path_key and isinstance(tab_state, dict):
            state = tab_state.get(path_key) or {}
        document = state.get("editor_document") if isinstance(state, dict) else None
        if document is not None and hasattr(document, "toPlainText"):
            try:
                return str(document.toPlainText())
            except Exception:
                log.debug("Could not read the editor buffer for speech", exc_info=True)
        current = getattr(window, "_current_file", None)
        if current is None:
            return ""
        try:
            from .md_converter import read_text

            result = read_text(Path(current))
        except Exception:
            log.debug("Could not read the file for speech", exc_info=True)
            return ""
        return result[0] if result else ""

    def _run_js(self, script: str, callback: Callable[[Any], None] | None = None) -> None:
        renderer = getattr(self.window, "_renderer", None)
        try:
            if renderer is not None and callable(getattr(renderer, "runJavaScript", None)):
                if callback is None:
                    renderer.runJavaScript(script)
                else:
                    renderer.runJavaScript(script, callback)
                return
            page = renderer.page() if renderer is not None and callable(
                getattr(renderer, "page", None)
            ) else None
            runner = getattr(page, "runJavaScript", None)
            if callable(runner):
                if callback is None:
                    runner(script)
                else:
                    runner(script, callback)
                return
        except Exception:
            log.debug("Preview speech script failed", exc_info=True)
        if callback is not None:
            try:
                callback(None)
            except Exception:
                log.debug("Speech script callback failed", exc_info=True)

    def _disabled_message(self) -> str:
        window = self.window
        if getattr(window, "_edit_mode", False) and (
            getattr(window, "_active_edit_backend", "") == WYSIWYG_BACKEND
        ):
            return t("speech.office")
        if getattr(window, "_current_kind", "") != "markdown" or (
            getattr(window, "_current_file", None) is None
        ):
            return t("speech.not_markdown")
        return t("speech.unavailable")

    def _notify(self, message: str) -> None:
        self.last_status = message
        bar = getattr(self.window, "statusBar", None)
        if callable(bar):
            try:
                bar().showMessage(message, 4000)
            except Exception:
                log.debug("Could not show speech status", exc_info=True)

    def _settings(self) -> Any:
        module = sys.modules.get("app.window")
        settings_cls = getattr(module, "QSettings", None) if module is not None else None
        if settings_cls is None:
            from PySide6.QtCore import QSettings

            settings_cls = QSettings
        return settings_cls(SETTINGS_ORG, SETTINGS_APP)

    def _load_rate_index(self) -> int:
        try:
            return rate_index_for(self._settings().value(RATE_SETTING_KEY, "normal"))
        except Exception:
            return 1

    def _save_rate(self, key: str) -> None:
        try:
            settings = self._settings()
            settings.setValue(RATE_SETTING_KEY, key)
            sync = getattr(settings, "sync", None)
            if callable(sync):
                sync()
        except Exception:
            log.debug("Could not store the speech rate", exc_info=True)
