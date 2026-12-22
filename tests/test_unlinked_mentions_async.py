"""Unlinked mentions are scanned off the GUI thread (window freeze on opening a file)."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QTextCursor, QTextDocument
from shiboken6 import isValid

from app import unlinked_mentions
from app import window as window_mod
from app.backlinks_panel import BacklinksPanel
from app.unlinked_mentions import UnlinkedMention, UnlinkedMentionScan, scan_unlinked_mentions
from tests import test_library_watch as watch_tests
from tests.test_window_integration import _dispose_window

isolated_window_env = watch_tests.isolated_window_env
_pump = watch_tests._pump

_KIND = Qt.ItemDataRole.UserRole
_BLOCK_S = 20.0  # a scan on the GUI thread would freeze it this long


class _Call:
    def __init__(self, path, kwargs):
        self.name = Path(path).name
        self.text = kwargs.get("current_text")
        self.thread = threading.current_thread()
        self.release = threading.Event()


class _Gate:
    """Stands in for scan_unlinked_mentions; each call blocks until released.

    Like a scan stuck on an offline share, a blocked call ignores its cancel
    flag.
    """

    def __init__(self):
        self.calls: list[_Call] = []
        self.blocking = True
        self.error: Exception | None = None
        self.running = 0
        self.max_running = 0
        self._changed = threading.Condition()

    def scan(self, path, roots, **kwargs):
        call = _Call(path, kwargs)
        with self._changed:
            if not self.blocking:
                call.release.set()
            self.calls.append(call)
            self.running += 1
            self.max_running = max(self.max_running, self.running)
            self._changed.notify_all()
        try:
            call.release.wait(_BLOCK_S)
            if self.error is not None:
                raise self.error
            return scan_unlinked_mentions(path, roots, **kwargs)
        finally:
            with self._changed:
                self.running -= 1

    def wait_call(self, index: int) -> _Call:
        """The call with *index*, once it runs; processes no Qt events."""
        with self._changed:
            assert self._changed.wait_for(lambda: len(self.calls) > index, 10)
            return self.calls[index]

    def open(self) -> None:
        with self._changed:
            self.blocking = False
            for call in self.calls:
                call.release.set()

    def reset(self) -> None:
        """Forget the finished calls and block the next ones."""
        with self._changed:
            assert self.running == 0
            self.calls.clear()
            self.max_running = 0
            self.blocking = True


def _scan_threads():
    return [thread for thread in threading.enumerate() if thread.name == "unlinked-mentions"]


@pytest.fixture
def gate(monkeypatch):
    gate = _Gate()
    monkeypatch.setattr(unlinked_mentions, "scan_unlinked_mentions", gate.scan)
    yield gate
    gate.open()
    for thread in _scan_threads():
        thread.join(10)
        assert not thread.is_alive()


@pytest.fixture
def lib(tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "Target.md").write_text("# Target\n", encoding="utf-8")
    (lib / "Other.md").write_text("# Other\n", encoding="utf-8")
    (lib / "Source.md").write_text("see [[Target]]\n", encoding="utf-8")
    (lib / "Plain.md").write_text(
        "Target in prose\n\nOther in prose\n\nBanana Plan in prose\n", encoding="utf-8"
    )
    monkeypatch.setattr(watch_tests._FakeStore, "roots", [lib])
    return lib


@pytest.fixture
def window(qapp, gate, lib, isolated_window_env, monkeypatch):
    """A window with a real backlinks panel, no document and nothing running."""
    monkeypatch.setattr(window_mod.MainWindow, "_check_updates_silent", lambda self: None)
    window = window_mod.MainWindow()
    try:
        window._panel.backlinks = BacklinksPanel(lambda path: None, window._panel)
        window._refresh_link_index(force=True)
        assert _pump(lambda: _index_idle(window))
        assert gate.calls == []  # no document, no scan
        yield window
    finally:
        if isValid(window):
            window._confirm_close_all_edits = lambda: True
        _dispose_window(window)


def _index_idle(window) -> bool:
    return window._link_thread is None and window._library_watcher._thread is None


def _rows(window, kind):
    """(file name, line) of the panel rows of *kind*; line is None for backlinks."""
    rows = window._panel.backlinks._list
    items = [rows.item(index) for index in range(rows.count())]
    return [
        (Path(item.data(_KIND + 1)).name, item.data(_KIND + 2))
        for item in items
        if item.data(_KIND) == kind
    ]


def _open_settled(window, gate, path):
    """Open *path*, let its scan finish, then block the next scans."""
    gate.open()
    window.open_path(str(path))
    assert _pump(lambda: _index_idle(window) and window._mentions_key is not None)
    gate.reset()


def _set_buffer(window, path, text, cls=QTextDocument):
    document = cls(window)
    document.setPlainText(text)
    window._tab_state[str(path)]["editor_document"] = document
    return document


# ------------------------------------------------------- the GUI never waits
def test_refresh_returns_while_the_scan_is_blocked(window, gate, lib, monkeypatch):
    _open_settled(window, gate, lib / "Target.md")
    window._drop_mentions()
    needle_threads = []
    real_needles = unlinked_mentions.document_needles

    def recording_needles(*args):
        needle_threads.append(threading.current_thread())
        return real_needles(*args)

    monkeypatch.setattr(unlinked_mentions, "document_needles", recording_needles)

    started = time.monotonic()
    window._refresh_backlinks()
    assert time.monotonic() - started < 1.0
    call = gate.wait_call(0)
    assert call.thread is not threading.current_thread()
    assert needle_threads == [call.thread]
    assert _rows(window, "backlink") == [("Source.md", None)]
    assert _rows(window, "mention") == []

    call.release.set()
    assert _pump(lambda: window._mentions_scan is None)
    assert _rows(window, "backlink") == [("Source.md", None)]
    assert _rows(window, "mention") == [("Plain.md", 1)]


def test_open_path_returns_while_the_scan_is_blocked(window, gate, lib):
    started = time.monotonic()
    window.open_path(str(lib / "Target.md"))
    assert time.monotonic() - started < 2.0
    call = gate.wait_call(0)
    assert call.thread is not threading.current_thread()
    assert not call.release.is_set()
    assert window._current_file == lib / "Target.md"
    assert _rows(window, "backlink") == [("Source.md", None)]
    assert _rows(window, "mention") == []

    call.release.set()
    assert _pump(lambda: _rows(window, "mention") == [("Plain.md", 1)])


def test_request_touches_no_filesystem_on_the_gui_thread(window, gate, lib, monkeypatch):
    _open_settled(window, gate, lib / "Target.md")
    window._drop_mentions()
    gui = threading.current_thread()
    touched = []

    def spy_on(name):
        real = getattr(Path, name)

        def spy(self, *args, **kwargs):
            if threading.current_thread() is gui:
                touched.append((name, str(self)))
            return real(self, *args, **kwargs)

        monkeypatch.setattr(Path, name, spy)

    for name in ("exists", "is_dir", "is_file", "stat", "resolve", "read_text"):
        spy_on(name)
    window._refresh_backlinks()
    gate.wait_call(0).release.set()
    assert _pump(lambda: window._mentions_scan is None)
    assert _rows(window, "mention") == [("Plain.md", 1)]
    assert touched == []


def test_applied_result_equals_a_direct_scan(window, gate, lib):
    for index in range(4):
        (lib / f"More{index}.md").write_text("x\nTarget again\nTarget\n", encoding="utf-8")
    gate.open()
    window.open_path(str(lib / "Target.md"))
    assert _pump(lambda: window._mentions_key is not None)
    direct = scan_unlinked_mentions(lib / "Target.md", window._link_index_roots())
    assert len(direct) == 9
    assert window._mentions == direct
    assert _rows(window, "mention") == [(Path(m.path).name, m.line) for m in direct]


# ------------------------------------------------------------- stale results
def test_result_of_the_previous_document_is_dropped(window, gate, lib):
    window.open_path(str(lib / "Target.md"))
    first = window._mentions_scan
    gate.wait_call(0)
    assert _pump(lambda: _index_idle(window))
    window.open_path(str(lib / "Other.md"))
    assert first.cancel.is_set()
    assert len(gate.calls) == 1  # the blocked scan is not joined by a second one

    gate.calls[0].release.set()
    assert _pump(lambda: len(gate.calls) == 2)
    assert gate.calls[1].name == "Other.md"
    assert window._mentions == [] and _rows(window, "mention") == []
    window._on_mentions_report(first, [UnlinkedMention("stale.md", 1, "stale", "Target")])
    assert _rows(window, "mention") == []

    gate.calls[1].release.set()
    assert _pump(lambda: window._mentions_scan is None)
    assert _rows(window, "mention") == [("Plain.md", 3)]


@pytest.mark.parametrize("target", ["empty", "pdf"])
def test_leaving_markdown_keeps_the_panel_clear(window, gate, lib, target):
    window.open_path(str(lib / "Target.md"))
    scan = window._mentions_scan
    gate.wait_call(0)
    if target == "pdf":
        pdf = lib / "paper.pdf"
        pdf.write_bytes(b"%PDF-1.4\n")
        window.open_path(str(pdf))
        assert window._current_kind == "pdf"
    else:
        window._show_empty_state()
    assert scan.cancel.is_set() and window._mentions_pending is None
    gate.open()
    assert _pump(lambda: window._mentions_scan is None and _index_idle(window))
    window._refresh_backlinks()
    assert window._mentions_scan is None and len(gate.calls) == 1
    assert _rows(window, "mention") == [] and _rows(window, "backlink") == []


# ------------------------------------------------------------- deduplication
def test_opening_a_file_scans_once(window, gate, lib):
    """In flight, when the link index is ready, and after the scan completed."""
    outside = lib.parent / "outside"
    outside.mkdir()
    note = outside / "Target.md"  # a new root: opening it rebuilds the index
    note.write_text("# Target\n", encoding="utf-8")
    index = window._link_index
    window.open_path(str(note))
    assert window._link_thread is not None
    scan = window._mentions_scan
    gate.wait_call(0)
    window._refresh_backlinks()
    assert _pump(lambda: _index_idle(window))
    assert window._link_index is not index
    assert window._mentions_scan is scan and not scan.cancel.is_set()
    assert window._mentions_pending is None

    gate.open()
    assert _pump(lambda: window._mentions_scan is None)
    window._refresh_backlinks()
    window._refresh_link_index()
    assert window._mentions_scan is None
    assert len(gate.calls) == 1
    # The library's own Target.md is another file that names this one.
    assert _rows(window, "mention") == [("Plain.md", 1), ("Target.md", 1)]


def test_index_ready_after_the_scan_does_not_rescan(window, gate, lib):
    _open_settled(window, gate, lib / "Target.md")
    window._on_link_index_ready(window._link_index)
    assert window._mentions_scan is None and gate.calls == []
    assert _rows(window, "mention") == [("Plain.md", 1)]


def test_forced_refresh_rescans_and_keeps_the_last_mentions_meanwhile(window, gate, lib):
    _open_settled(window, gate, lib / "Target.md")
    (lib / "New.md").write_text("Target is new\n", encoding="utf-8")
    window._refresh_link_index(force=True)
    gate.wait_call(0)
    assert _rows(window, "mention") == [("Plain.md", 1)]  # no flicker
    gate.open()
    assert _pump(lambda: window._mentions_scan is None and _index_idle(window))
    assert _rows(window, "mention") == [("New.md", 1), ("Plain.md", 1)]
    assert len(gate.calls) == 1


def test_forced_refresh_during_an_index_build_is_not_missed(window, gate, lib, monkeypatch):
    _open_settled(window, gate, lib / "Target.md")
    release_build = threading.Event()
    real_collect = window_mod.collect_markdown_files

    def blocked_collect(roots, **kwargs):
        release_build.wait(10)
        return real_collect(roots, **kwargs)

    monkeypatch.setattr(window_mod, "collect_markdown_files", blocked_collect)
    try:
        window._refresh_link_index(force=True)
        gate.open()
        assert _pump(lambda: window._mentions_scan is None)
        assert window._link_thread is not None
        (lib / "New.md").write_text("Target is new\n", encoding="utf-8")
        window._refresh_link_index(force=True)
        assert window._link_refresh_pending
        assert _pump(lambda: ("New.md", 1) in _rows(window, "mention"))
        (lib / "Newer.md").write_text("Target is newer\n", encoding="utf-8")
    finally:
        release_build.set()
    # The queued rebuild reads the library again, and so do the mentions.
    assert _pump(lambda: _index_idle(window) and window._mentions_scan is None)
    assert window._mentions_key[2] == window._mentions_epoch
    assert ("Newer.md", 1) in _rows(window, "mention")


def test_changed_buffer_rescans_and_the_text_is_read_only_then(window, gate, lib):
    path = lib / "Target.md"
    reads = []

    class CountingDocument(QTextDocument):
        def toPlainText(self):
            reads.append(1)
            return super().toPlainText()

    _open_settled(window, gate, path)
    gate.open()
    document = _set_buffer(window, path, "# Banana\n", CountingDocument)
    window._refresh_backlinks()
    assert _pump(lambda: window._mentions_scan is None)
    assert [call.text for call in gate.calls] == ["# Banana\n"]
    window._refresh_backlinks()
    assert window._mentions_scan is None and len(reads) == 1

    cursor = QTextCursor(document)
    cursor.setPosition(len("# Banana"))
    cursor.insertText(" Plan")
    window._refresh_backlinks()
    assert _pump(lambda: window._mentions_scan is None)
    assert [call.text for call in gate.calls] == ["# Banana\n", "# Banana Plan\n"]
    assert len(reads) == 2
    assert _rows(window, "mention") == [("Plain.md", 1), ("Plain.md", 5)]


def test_typing_during_a_scan_does_not_discard_its_result(window, gate, lib):
    path = lib / "Target.md"
    _open_settled(window, gate, path)
    document = _set_buffer(window, path, "# Target\n")
    window._drop_mentions()
    window._refresh_backlinks()
    gate.wait_call(0)
    QTextCursor(document).insertText("typed ")  # nothing refreshes until the save
    gate.open()
    assert _pump(lambda: window._mentions_scan is None)
    assert _rows(window, "mention") == [("Plain.md", 1)]
    window._refresh_backlinks()  # but the next refresh does notice the edit
    assert window._mentions_scan is not None
    assert _pump(lambda: window._mentions_scan is None)
    assert [call.text for call in gate.calls] == ["# Target\n", "typed # Target\n"]


# ------------------------------------------------------------ bounded threads
def test_one_scan_at_a_time_and_only_the_newest_request_follows(window, gate, lib):
    path = lib / "Target.md"
    _open_settled(window, gate, path)
    document = _set_buffer(window, path, "one\n")
    window._refresh_backlinks()
    scan = window._mentions_scan
    gate.wait_call(0)
    for text in ("two\n", "three\n", "# Banana Plan\n"):
        document.setPlainText(text)
        window._refresh_backlinks()
        window._refresh_backlinks()  # the same request again changes nothing
    assert window._mentions_scan is scan and scan.cancel.is_set()
    assert len(_scan_threads()) == 1

    gate.calls[0].release.set()
    assert _pump(lambda: len(gate.calls) == 2)
    assert window._mentions_pending is None
    gate.calls[1].release.set()
    assert _pump(lambda: window._mentions_scan is None)
    assert [call.text for call in gate.calls] == ["one\n", "# Banana Plan\n"]
    assert gate.max_running == 1
    assert _rows(window, "mention") == [("Plain.md", 1), ("Plain.md", 5)]


def test_request_equal_to_a_cancelled_scan_runs_again(window, gate, lib):
    path = lib / "Target.md"
    _open_settled(window, gate, path)
    _set_buffer(window, path, "# Banana Plan\n")
    window._refresh_backlinks()
    gate.wait_call(0)
    window._cancel_mentions_scan()
    window._refresh_backlinks()
    assert window._mentions_pending is not None
    gate.open()
    assert _pump(lambda: window._mentions_scan is None)
    assert _rows(window, "mention") == [("Plain.md", 1), ("Plain.md", 5)]


def test_scan_holds_no_qt_object(window, gate, lib):
    window.open_path(str(lib / "Target.md"))
    scan = window._mentions_scan
    assert scan is not None and scan.is_alive()
    assert watch_tests._qt_objects_held_by(scan) == []


# ------------------------------------------------------------------- failures
def test_failed_scan_is_retried_by_the_next_refresh_only(window, gate, lib, caplog):
    _open_settled(window, gate, lib / "Target.md")
    window._drop_mentions()
    gate.error = ValueError("broken note")
    gate.open()
    with caplog.at_level(logging.WARNING, logger="app.unlinked_mentions"):
        window._refresh_backlinks()
        assert _pump(lambda: window._mentions_scan is None)
    assert "broken note" in caplog.text
    QCoreApplication.processEvents()
    assert window._mentions_scan is None and len(gate.calls) == 1  # no loop
    assert _rows(window, "backlink") == [("Source.md", None)]
    assert _rows(window, "mention") == []

    gate.error = None
    window._refresh_backlinks()
    assert _pump(lambda: window._mentions_scan is None)
    assert _rows(window, "mention") == [("Plain.md", 1)]


def test_scan_that_cannot_start_leaves_nothing_in_flight(
    window, gate, lib, monkeypatch, caplog
):
    _open_settled(window, gate, lib / "Target.md")
    window._drop_mentions()
    gate.open()
    with monkeypatch.context() as patch:
        patch.setattr(UnlinkedMentionScan, "start", watch_tests._refuse_to_start)
        with caplog.at_level(logging.WARNING, logger="app.window"):
            window._refresh_backlinks()
    assert "Could not start the unlinked mention scan" in caplog.text
    assert window._mentions_scan is None
    window._refresh_backlinks()
    assert _pump(lambda: window._mentions_scan is None)
    assert _rows(window, "mention") == [("Plain.md", 1)]


@pytest.mark.parametrize("outcome", ["done", "failed", "cancelled"])
def test_scan_reports_exactly_once(gate, lib, outcome):
    reports = []
    scan = UnlinkedMentionScan(
        "key", str(lib / "Target.md"), [str(lib)], None, lambda *args: reports.append(args)
    )
    if outcome == "failed":
        gate.error = ValueError("broken note")
    if outcome == "cancelled":
        scan.cancel.set()
    gate.open()
    scan.start()
    assert scan.wait(10) and not scan.is_alive()
    assert len(reports) == 1
    reporter, mentions = reports[0]
    assert reporter is scan
    assert (mentions is not None) == (outcome == "done")


# ---------------------------------------------------------------------- close
def test_close_does_not_wait_for_a_blocked_scan(window, gate, lib):
    window.open_path(str(lib / "Target.md"))
    assert _pump(lambda: _index_idle(window))
    scan = window._mentions_scan
    gate.wait_call(0)

    window._confirm_close_all_edits = lambda: False  # the user presses Cancel
    assert window.close() is False
    assert window._mentions_scan is scan and not scan.cancel.is_set()

    window._confirm_close_all_edits = lambda: True
    started = time.monotonic()
    assert window.close() is True
    assert time.monotonic() - started < 1.0
    assert scan.cancel.is_set() and scan.is_alive()

    gate.open()
    assert _pump(lambda: window._mentions_scan is None)  # the late report
    assert _rows(window, "mention") == []

    window.bring_to_front()  # a closed main window is only hidden
    window._refresh_backlinks()
    assert _pump(lambda: _rows(window, "mention") == [("Plain.md", 1)])


_BLOCKED_SCRIPT = watch_tests._WINDOW_SCRIPT_PREAMBLE + r'''
from PySide6.QtCore import QTimer
from shiboken6 import delete
from app import unlinked_mentions

mode = sys.argv[1]
entered, release = threading.Event(), threading.Event()
def blocked_scan(path, roots, **kw):
    entered.set()
    release.wait(60)
    return []
unlinked_mentions.scan_unlinked_mentions = blocked_scan

w = window_mod.MainWindow()
w.open_path(str(tmp / "n.md"))
scan = w._mentions_scan
assert entered.wait(10) and scan.is_alive()
deadline = time.monotonic() + 20
while w._link_thread is not None and time.monotonic() < deadline:
    QCoreApplication.processEvents()
    time.sleep(0.01)

if mode == "quit":  # no window was closed: only aboutToQuit can cancel
    QTimer.singleShot(0, app.quit)
    app.exec()
    assert isValid(w)
elif mode == "destroyed":  # no close and no DeferredDelete event either
    delete(w)
else:
    w.close()
    w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(w)
assert scan.cancel.is_set() and scan.is_alive()
if mode in ("destroyed", "deleted"):
    release.set()  # it now reports to a window that is gone
    assert scan.wait(10)
    for _ in range(20):
        QCoreApplication.processEvents()
print("OK", flush=True)
sys.exit(0)
'''


@pytest.mark.parametrize("mode", ["deleted", "destroyed", "exit", "quit"])
def test_window_or_process_ending_during_a_scan_does_not_crash(tmp_path, mode):
    started = time.monotonic()
    proc = watch_tests._run_script(tmp_path, _BLOCKED_SCRIPT, mode)
    assert proc.returncode == 0, proc.stderr
    assert "OK" in proc.stdout
    assert "Traceback" not in proc.stderr and "QThread: Destroyed" not in proc.stderr
    assert time.monotonic() - started < 50  # not held up until the scan gives in


# -------------------------------------------------------------- should_cancel
def test_should_cancel_stops_the_scan_early(tmp_path, monkeypatch):
    for index in range(20):
        (tmp_path / f"n{index:02}.md").write_text("Topic here\n", encoding="utf-8")
    cancel = threading.Event()
    reads = []
    real_read = unlinked_mentions._read_local_text

    def reading(path):
        reads.append(path)
        if len(reads) == 3:
            cancel.set()
        return real_read(path)

    monkeypatch.setattr(unlinked_mentions, "_read_local_text", reading)
    options = {"needles": ("Topic",), "should_cancel": cancel.is_set}
    current = tmp_path / "Topic.md"
    assert scan_unlinked_mentions(current, [tmp_path], **options) == []
    assert len(reads) == 3

    reads.clear()
    assert scan_unlinked_mentions(current, [tmp_path], **options) == []
    assert reads == []


def test_should_cancel_stops_the_walk_inside_a_directory(tmp_path, monkeypatch):
    for index in range(20):
        (tmp_path / f"n{index:02}.md").write_text("Topic\n", encoding="utf-8")
    resolved = []
    real_resolve = unlinked_mentions.resolved_mention_path

    def resolving(path):
        resolved.append(path)
        return real_resolve(path)

    monkeypatch.setattr(unlinked_mentions, "resolved_mention_path", resolving)
    files = unlinked_mentions._iter_markdown_files([tmp_path], lambda: len(resolved) >= 5)
    assert files == [] and len(resolved) < 10


@pytest.mark.parametrize("limit", [200, 3])
def test_an_unused_should_cancel_changes_nothing(tmp_path, monkeypatch, limit):
    monkeypatch.setattr(unlinked_mentions, "_MAX_MENTIONS", limit)
    sub = tmp_path / "sub"
    sub.mkdir()
    for index in range(4):
        for folder in (tmp_path, sub):
            (folder / f"n{index}.md").write_text("Topic\nx\nTopic\n", encoding="utf-8")
    current = tmp_path / "Topic.md"
    current.write_text("# Topic\n", encoding="utf-8")
    plain = scan_unlinked_mentions(current, [tmp_path, sub])
    assert len(plain) == min(limit, 16)
    assert plain == scan_unlinked_mentions(
        current, [tmp_path, sub], should_cancel=lambda: False
    )
