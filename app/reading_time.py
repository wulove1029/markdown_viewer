"""Estimate Markdown reading time from CJK characters and English words."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

# Adult silent-reading rates used by the status bar. One CJK character is one
# unit; a Latin word (letters, digits, or an internal apostrophe/hyphen) is one
# unit. The two rates add, so mixed paragraphs are not forced into either model.
CJK_CHARACTERS_PER_MINUTE = 400
WORDS_PER_MINUTE = 200

_FRONT_MATTER = re.compile(r"\A---\r?\n.*?\r?\n---(?:\r?\n|$)", re.DOTALL)
_FENCE = re.compile(r"```.*?```", re.DOTALL)
_URL = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_CJK = re.compile(
    "["
    "\u3400-\u4dbf"
    "\u4e00-\u9fff"
    "\uf900-\ufaff"
    "\u3040-\u30ff"
    "\u31f0-\u31ff"
    "\uac00-\ud7af"
    "]"
)
_WORD = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")


@dataclass(frozen=True)
class ReadingEstimate:
    """Countable source units and the resulting duration in minutes."""

    cjk_chars: int
    words: int
    minutes: float

    @property
    def empty(self) -> bool:
        return self.cjk_chars == 0 and self.words == 0


def estimate_reading_time(text: str) -> ReadingEstimate:
    """Return a reading estimate for Markdown *text*.

    YAML front matter, fenced code, and URLs are not part of the prose the
    reader is estimated to read. Punctuation and whitespace add nothing.
    """
    source = text if isinstance(text, str) else ""
    source = _FRONT_MATTER.sub("", source, count=1)
    source = _FENCE.sub(" ", source)
    source = _URL.sub(" ", source)
    cjk_chars = len(_CJK.findall(source))
    words = len(_WORD.findall(source))
    minutes = (cjk_chars / CJK_CHARACTERS_PER_MINUTE) + (words / WORDS_PER_MINUTE)
    return ReadingEstimate(cjk_chars, words, minutes)


def _clamp_progress(progress: float) -> float:
    try:
        value = float(progress)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(value):
        return 0.0
    return min(1.0, max(0.0, value))


def _round_minutes(minutes: float) -> int:
    return max(1, int(math.floor(minutes + 0.5)))


def format_minutes(minutes: float) -> str:
    """Format a duration. Anything under half a minute stays '不到 1 分鐘'."""
    if not math.isfinite(minutes) or minutes < 0.5:
        return "不到 1 分鐘"
    return f"{_round_minutes(minutes)} 分鐘"


def remaining_minutes(estimate: ReadingEstimate, progress: float) -> float:
    """Minutes still ahead of *progress* (0 at the start, 1 at the end)."""
    if estimate.empty:
        return 0.0
    done = _clamp_progress(progress)
    return max(0.0, estimate.minutes * (1.0 - done))


def status_suffix(estimate: ReadingEstimate, progress: float) -> str:
    """Text appended after 「閱讀 xx% · 章節」. Empty when there is nothing to read."""
    if estimate.empty:
        return ""
    done = _clamp_progress(progress)
    if estimate.minutes < 0.5:
        if done >= 0.999:
            return " · 已讀完"
        return " · 不到 1 分鐘"
    total = f"約 {_round_minutes(estimate.minutes)} 分鐘"
    remaining = remaining_minutes(estimate, done)
    if done >= 0.999 or remaining <= 0:
        tail = "已讀完"
    elif remaining < 0.5:
        tail = "剩餘不到 1 分鐘"
    else:
        tail = f"剩餘 {_round_minutes(remaining)} 分鐘"
    return f" · {total} · {tail}"
