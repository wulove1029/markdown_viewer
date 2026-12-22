"""Text-to-speech state, segmentation, highlight scripts, and packaging hooks."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMainWindow, QPushButton

from app.speech_reading import (
    RATE_PRESETS,
    SpeechPlayback,
    SpeechSegment,
    SpeechState,
    blocks_from_markdown,
    clear_script,
    highlight_script,
    mark_script,
    parse_blocks_payload,
    prepare_script,
    probe_speech,
    segments_from_html,
    segments_from_markdown,
    split_sentences,
)
from app.theme import get_theme
from tests import test_window_integration as integration

_clean_settings = integration._clean_settings
_isolated_recovery_store = integration._isolated_recovery_store
_window_fakes = integration._window_fakes
make_window = integration.make_window
md_files = integration.md_files

ROOT = Path(__file__).resolve().parents[1]


class FakeBackend:
    def __init__(self, available=True, can_pause=True, fail_say=False):
        self.available = available
        self.can_pause = can_pause
        self.fail_say = fail_say
        self.pause_accepted = False
        self.calls = []
        self.rate = None
        self.on_finished = None
        self.on_error = None
        self.reason = "" if available else "no-engine"

    def say(self, text):
        self.calls.append(("say", text))
        if self.fail_say:
            raise RuntimeError("engine died")
        self.pause_accepted = False

    def pause(self):
        self.calls.append(("pause",))
        if self.can_pause:
            self.pause_accepted = True
        else:
            self.stop()

    def resume(self):
        self.calls.append(("resume",))
        self.pause_accepted = False

    def stop(self):
        self.calls.append(("stop",))
        self.pause_accepted = False

    def set_rate(self, rate):
        self.rate = rate
        self.calls.append(("rate", rate))

    def finish(self):
        callback = self.on_finished
        if callback is not None:
            callback()


def _says(backend):
    return [call[1] for call in backend.calls if call and call[0] == "say"]


def test_split_sentences_handles_cjk_english_decimals_and_abbreviations():
    assert split_sentences("") == []
    assert split_sentences("   ") == []
    assert split_sentences("你好。世界！") == ["你好。", "世界！"]
    assert split_sentences("Pi is 3.14 today.") == ["Pi is 3.14 today."]
    assert split_sentences("See e.g. the note. Done.") == ["See e.g. the note.", "Done."]
    assert split_sentences("Hello. World.") == ["Hello.", "World."]
    assert split_sentences("Wait... Next.") == ["Wait...", "Next."]


def test_markdown_blocks_skip_code_math_and_front_matter():
    text = """---
title: Hidden
---

# 可見

段落一。段落二。

```python
print("no")
```

    indented()

$$
e=mc^2
$$

> 引用一句。

- 項目一
- [ ] 待辦

| 欄 | 值 |
| --- | --- |
| 甲 | 乙 |

看 [連結](http://example.com) 與 `行內碼`。
"""
    blocks = blocks_from_markdown(text)
    joined = "\n".join(block.text for block in blocks)
    assert "Hidden" not in joined
    assert "print" not in joined
    assert "indented" not in joined
    assert "e=mc" not in joined
    assert "example.com" not in joined
    assert any(block.text == "可見" for block in blocks)
    paragraph = next(block for block in blocks if "段落一" in block.text)
    assert split_sentences(paragraph.text) == ["段落一。", "段落二。"]
    assert any("引用一句" in block.text for block in blocks)
    assert any(block.text == "項目一" for block in blocks)
    assert any(block.text == "待辦" for block in blocks)
    assert any("甲" in block.text and "乙" in block.text for block in blocks)
    assert any("連結" in block.text and "行內碼" in block.text for block in blocks)
    assert all(block.line is not None and block.line >= 0 for block in blocks)


def test_empty_and_code_only_documents_have_no_segments():
    assert segments_from_markdown("") == []
    assert segments_from_markdown("```\nprint(1)\n```\n") == []
    assert segments_from_markdown("<!-- hidden -->\n") == []


def test_html_skips_unreadable_elements_and_does_not_duplicate_items():
    html = """
    <article>
      <h1 data-src-start="0">標題</h1>
      <p data-src-start="2">第一句。第二句。</p>
      <div class="highlight"><pre><code>print(1)</code></pre></div>
      <pre class="mermaid">graph TD</pre>
      <nav class="md-toc"><a>目錄</a></nav>
      <div class="frontmatter">title: secret</div>
      <ul><li><p data-src-start="8">清單項目</p></li></ul>
      <blockquote><p>引用</p></blockquote>
    </article>
    """
    segments = segments_from_html(html)
    texts = [segment.text for segment in segments]
    blob = " ".join(texts)
    assert "print(1)" not in blob
    assert "graph TD" not in blob
    assert "目錄" not in blob
    assert "secret" not in blob
    assert texts.count("清單項目") == 1
    assert "第一句。" in texts
    assert "第二句。" in texts
    assert "引用" in texts
    first = next(segment for segment in segments if segment.text == "第一句。")
    assert first.block_id == first.id[:-2] or first.sentence_index == 0
    assert first.line == 2


def test_bad_prepare_payload_is_ignored():
    assert parse_blocks_payload(None) == []
    assert parse_blocks_payload("{") == []
    assert parse_blocks_payload(json.dumps({"text": "nope"})) == []
    blocks = parse_blocks_payload(json.dumps([
        {"id": "b0", "line": "4", "text": "  可讀  "},
        {"id": "bad id", "line": "nope", "text": "也讀"},
        {"text": "   "},
    ]))
    assert blocks[0].id == "b0"
    assert blocks[0].line == 4
    assert blocks[0].text == "可讀"
    assert blocks[1].id == "b1"
    assert blocks[1].line is None


def test_highlight_scripts_scroll_clear_and_reject_unsafe_ids():
    segments = segments_from_markdown("甲。乙。")
    script = highlight_script(segments[0])
    assert "mdv-tts-current" in script
    assert "scrollIntoView" in script
    assert "data-tts-id" in script
    assert "mdvUnwrap" in clear_script()
    prepare = prepare_script()
    for token in ("pre, code", ".mermaid", ".highlight", "data-tts-id", "mdvPrepare"):
        assert token in prepare
    marked = mark_script(segments)
    assert "mdvMarkPlan" in marked
    assert "甲" in marked
    unsafe = SpeechSegment("b0s0", "bad id", 0, 0, "no")
    assert highlight_script(unsafe).rstrip().endswith("return false;\n})()")
    quoted = SpeechSegment("b0s0", "b0", None, 0, 'he said "hi"')
    assert r'\"hi\"' in mark_script([quoted])
    assert ".mdv-tts-current" in (ROOT / "app" / "md_converter.py").read_text(encoding="utf-8")


def test_playback_pause_resume_stop_and_rate():
    backend = FakeBackend()
    cleared = []
    highlights = []
    finished = []
    playback = SpeechPlayback(
        backend,
        on_highlight=highlights.append,
        on_clear=lambda: cleared.append("cleared"),
        on_idle=lambda: finished.append("done"),
    )
    segments = segments_from_markdown("# 標題\n\n你好。世界。")
    assert playback.play(segments) == "speaking"
    assert _says(backend) == ["標題"]
    assert highlights[-1].text == "標題"
    assert playback.pause() == "paused"
    backend.finish()
    assert playback.state is SpeechState.PAUSED
    assert playback.current.text == "標題"
    assert playback.resume() == "speaking"
    assert ("resume",) in backend.calls
    playback.stop()
    assert playback.state is SpeechState.IDLE
    assert playback.segments == []
    assert cleared
    assert finished == []

    backend.calls.clear()
    playback.play(segments)
    assert playback.cycle_rate().key == "fast"
    assert backend.rate == RATE_PRESETS[2].qt_rate
    assert playback.cycle_rate().key == "slow"
    assert playback.cycle_rate().key == "normal"
    backend.finish()
    backend.finish()
    backend.finish()
    assert playback.state is SpeechState.IDLE
    assert finished == ["done"]


def test_resume_without_pause_support_replays_the_sentence():
    backend = FakeBackend(can_pause=False)
    playback = SpeechPlayback(backend)
    playback.play(segments_from_markdown("只有一句。"))
    playback.pause()
    assert ("stop",) in backend.calls
    assert playback.state is SpeechState.PAUSED
    playback.resume()
    assert _says(backend) == ["只有一句。", "只有一句。"]


def test_say_errors_skip_ahead_without_raising():
    backend = FakeBackend(fail_say=True)
    playback = SpeechPlayback(backend)
    assert playback.play(segments_from_markdown("甲。乙。")) == "idle"
    assert playback.state is SpeechState.IDLE
    assert _says(backend) == ["甲。", "乙。"]


def test_unavailable_backend_never_speaks():
    backend = FakeBackend(available=False)
    playback = SpeechPlayback(backend)
    assert playback.play(segments_from_markdown("有字。")) == "unavailable"
    assert _says(backend) == []
    assert playback.stop() == "unavailable"


class ScriptRenderer(QObject):
    content_ready = Signal(int, str, bool)

    def __init__(self, payload):
        super().__init__()
        self.payload = payload
        self.scripts = []
        self._render_generation = 3

    def runJavaScript(self, script, callback=None):
        self.scripts.append(script)
        if callback is None:
            return
        if "return mdvPrepare();" in script:
            callback(self.payload)
        else:
            callback(True)


class Host(QMainWindow):
    def __init__(self, path: Path, payload: str):
        super().__init__()
        self._theme = get_theme("light")
        self._current_kind = "markdown"
        self._current_file = path
        self._active_path = str(path)
        self._tab_state = {}
        self._edit_mode = False
        self._active_edit_backend = "source"
        self._view_mode = "preview"
        self._renderer = ScriptRenderer(payload)
        from app.speech_reading import SpeechReader

        self._speech_reader = SpeechReader(self)


def test_reader_coordinates_highlights_and_clears_on_stop(qapp, tmp_path):
    path = tmp_path / "doc.md"
    path.write_text("# 不會用到\n\n甲。乙。\n", encoding="utf-8")
    payload = json.dumps([{"id": "b0", "line": 2, "text": "甲。乙。"}])
    host = Host(path, payload)
    reader = host._speech_reader
    backend = FakeBackend()
    reader.use_backend(backend)
    reader.toggle()
    assert _says(backend) == ["甲。"]
    scripts = host._renderer.scripts
    assert any("return mdvPrepare();" in script for script in scripts)
    assert any("mdvMarkPlan" in script for script in scripts)
    highlights = [script for script in scripts if "return mdvHighlight(" in script]
    assert highlights and ', 0, 2' in highlights[-1]
    backend.finish()
    highlights = [
        script for script in host._renderer.scripts if "return mdvHighlight(" in script
    ]
    assert ', 1, 2' in highlights[-1]
    assert _says(backend) == ["甲。", "乙。"]
    reader.stop()
    assert reader.state is SpeechState.IDLE
    assert any("mdvUnwrap" in script for script in host._renderer.scripts)
    host._renderer.content_ready.emit(9, str(path), True)
    assert reader.state is SpeechState.IDLE


def test_reader_falls_back_when_preview_has_no_blocks(qapp, tmp_path):
    path = tmp_path / "doc.md"
    path.write_text("```\nprint(1)\n```\n\n正文。\n", encoding="utf-8")
    host = Host(path, "[]")
    reader = host._speech_reader
    backend = FakeBackend()
    reader.use_backend(backend)
    reader.toggle()
    assert _says(backend) == ["正文。"]
    assert "print" not in " ".join(_says(backend))


def test_reader_reports_empty_and_missing_engine(qapp, tmp_path):
    path = tmp_path / "empty.md"
    path.write_text("```\nonly code\n```\n", encoding="utf-8")
    host = Host(path, "[]")
    reader = host._speech_reader
    backend = FakeBackend()
    reader.use_backend(backend)
    reader.toggle()
    assert _says(backend) == []
    assert "沒有可朗讀" in reader.last_status

    reader.use_backend(FakeBackend(available=False))
    reader.toggle()
    assert "沒有可用的語音引擎" in reader.last_status
    assert reader.play_button.isEnabled()


def test_reader_stops_when_the_document_changes(qapp, tmp_path):
    path = tmp_path / "doc.md"
    path.write_text("還在讀。\n", encoding="utf-8")
    host = Host(path, "[]")
    reader = host._speech_reader
    backend = FakeBackend()
    reader.use_backend(backend)
    reader.toggle()
    assert _says(backend) == ["還在讀。"]
    host._current_file = tmp_path / "other.md"
    host._renderer.content_ready.emit(4, str(host._current_file), True)
    assert reader.state is SpeechState.IDLE
    assert ("stop",) in backend.calls
    assert any("mdvUnwrap" in script for script in host._renderer.scripts)


def test_rate_toggle_persists_for_the_next_reader(qapp, tmp_path):
    path = tmp_path / "doc.md"
    path.write_text("一句。\n", encoding="utf-8")
    host = Host(path, "[]")
    reader = host._speech_reader
    reader.use_backend(FakeBackend())
    preset = reader.cycle_rate()
    assert preset.key == "fast"
    assert "快" in reader.rate_button.toolTip()
    from app.speech_reading import SpeechReader

    again = SpeechReader(host)
    assert RATE_PRESETS[again._rate_index].key == "fast"


class _Enum:
    def __init__(self, name):
        self.name = name


class _EmptyEngines:
    @staticmethod
    def availableEngines():
        return []


class _BrokenEngines:
    @staticmethod
    def availableEngines():
        raise RuntimeError("plugin missing")


class _CreateFails:
    @staticmethod
    def availableEngines():
        return ["sapi"]

    def __init__(self, parent=None):
        raise OSError("dll missing")


class _ErrorState:
    deleted = False

    @staticmethod
    def availableEngines():
        return ["sapi"]

    def __init__(self, parent=None):
        self.parent = parent

    def state(self):
        return _Enum("Error")

    def error(self):
        return _Enum("Error")

    def errorString(self):
        return "no voice"

    def deleteLater(self):
        type(self).deleted = True


class _Ready:
    @staticmethod
    def availableEngines():
        return ["sapi"]

    def __init__(self, parent=None):
        self.parent = parent

    def state(self):
        return _Enum("Ready")

    def error(self):
        return _Enum("NoError")

    def engineCapabilities(self):
        return 0

    def availableLocales(self):
        return []


def test_probe_degrades_when_the_engine_is_missing_or_broken():
    missing = probe_speech(_EmptyEngines)
    assert missing.available is False
    assert missing.reason == "no-engine"
    assert missing.speech is None

    broken = probe_speech(_BrokenEngines)
    assert broken.available is False
    assert broken.reason.startswith("engines-failed")

    created = probe_speech(_CreateFails)
    assert created.available is False
    assert created.reason.startswith("create-failed")

    errored = probe_speech(_ErrorState)
    assert errored.available is False
    assert errored.speech is None
    assert _ErrorState.deleted is True

    ready = probe_speech(_Ready)
    assert ready.available is True
    assert ready.can_pause is False
    assert ready.speech is not None


def test_probe_import_failure_is_not_raised(monkeypatch):
    real_import = __import__

    def guarded(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "PySide6.QtTextToSpeech":
            raise ImportError("QtTextToSpeech is not installed")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr("builtins.__import__", guarded)
    result = probe_speech()
    assert result.available is False
    assert result.reason.startswith("import-failed")


def test_live_engine_probe_does_not_raise(qapp):
    """Listing engines must be safe. Constructing one is Windows-only here.

    On Windows CI, SAPI is an in-box API and construction should return rather
    than crash. Other platforms only ask which plugins exist, because starting
    speech-dispatcher in a headless session can hang.
    """
    result = probe_speech(construct=sys.platform == "win32")
    assert isinstance(result.available, bool)
    assert isinstance(result.reason, str) and result.reason


def test_toolbar_stops_speech_on_document_switch_and_close(make_window, md_files):
    first, second = md_files
    window = make_window()
    play = window.findChild(QPushButton, "speechPlayButton")
    stop = window.findChild(QPushButton, "speechStopButton")
    rate = window.findChild(QPushButton, "speechRateButton")
    assert play is not None and stop is not None and rate is not None
    assert play.accessibleName()
    assert "Ctrl+Alt+R" in window._speech_toggle_action.text()
    assert "Ctrl+Alt+S" in window._speech_stop_action.text()
    assert "Ctrl+Alt+Y" in window._speech_rate_action.text()
    assert not play.isEnabled()

    window.open_path(str(first))
    assert play.isEnabled()
    reader = window._speech_reader
    backend = FakeBackend()
    reader.use_backend(backend)
    reader.toggle()
    assert _says(backend)
    assert "First" in _says(backend)[0] or "Alpha" in _says(backend)[0]
    window.open_path(str(second))
    assert reader.state is SpeechState.IDLE
    assert ("stop",) in backend.calls

    backend.calls.clear()
    reader.use_backend(backend)
    reader.toggle()
    assert reader.state is SpeechState.SPEAKING
    window.close()
    assert reader.state is SpeechState.IDLE
    assert ("stop",) in backend.calls


def test_spec_mentions_texttospeech_and_plugin_merge():
    spec = (ROOT / "markdown_viewer.spec").read_text(encoding="utf-8")
    assert "PySide6.QtTextToSpeech" in spec
    assert "missing_texttospeech_binaries" in spec
    assert "texttospeech_plugin_files" in spec
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "PySide6>=" in requirements
    assert "QtTextToSpeech" in requirements
