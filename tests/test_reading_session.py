"""Wave 4.1B: reading time, persisted places, history, and bookmarks."""

from __future__ import annotations

import json
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtWidgets import (
    QDockWidget,
    QInputDialog,
    QMainWindow,
    QMenu,
    QPushButton,
)

from app.accessibility import find_shortcut_conflicts
from app.navigation_history import Location, NavigationHistory
from app.reading_bookmarks import (
    READING_BOOKMARKS_LIMIT,
    Bookmark,
    BookmarkStore,
    default_bookmark_name,
    is_unsafe_bookmark_path,
    migrate_reading_bookmarks,
    new_bookmark,
)
from app.reading_position import (
    MARKDOWN_READING_POSITIONS_LIMIT,
    load_reading_position,
    load_reading_positions,
    migrate_reading_positions,
    remember_reading_position,
    resolve_restore,
)
from app.reading_time import (
    estimate_reading_time,
    format_minutes,
    remaining_minutes,
    status_suffix,
)
from app.reading_tools import ReadingTools
from app.renderer import RendererView
from app.shortcuts import WINDOW_SHORTCUTS, shortcut_by_id
from app.theme import LIGHT
from app.window import MainWindow

_SIGNATURE = ("/library/note.md", 10, 20, 1, 2)
_ANCHOR = {"line": 40, "offset": -12.5}


def _ini(path: Path) -> QSettings:
    return QSettings(str(path), QSettings.Format.IniFormat)


def _location(path: str, kind: str = "markdown", position: int = 0) -> Location:
    return Location(path, kind, position)


# --- reading time -----------------------------------------------------------


def test_reading_time_counts_cjk_english_words_and_mixed_prose():
    chinese = estimate_reading_time("文" * 400)
    assert chinese.cjk_chars == 400 and chinese.words == 0
    assert chinese.minutes == pytest.approx(1.0)
    assert format_minutes(chinese.minutes) == "1 分鐘"

    english = estimate_reading_time(" ".join(["word"] * 200))
    assert english.words == 200 and english.cjk_chars == 0
    assert english.minutes == pytest.approx(1.0)

    mixed = estimate_reading_time(("字" * 400) + " " + " ".join(["word"] * 200))
    assert mixed.cjk_chars == 400 and mixed.words == 200
    assert mixed.minutes == pytest.approx(2.0)
    assert status_suffix(mixed, 0) == " · 約 2 分鐘 · 剩餘 2 分鐘"
    assert status_suffix(mixed, 0.5) == " · 約 2 分鐘 · 剩餘 1 分鐘"
    assert status_suffix(mixed, 1) == " · 約 2 分鐘 · 已讀完"
    assert status_suffix(mixed, 0.9) == " · 約 2 分鐘 · 剩餘不到 1 分鐘"


def test_reading_time_short_empty_and_non_prose_boundaries():
    assert estimate_reading_time("").empty
    assert estimate_reading_time("   \n\t").empty
    assert estimate_reading_time("。，、！？——…").empty
    assert status_suffix(estimate_reading_time(""), 0) == ""

    one = estimate_reading_time("中")
    assert one.minutes < 0.5
    assert status_suffix(one, 0) == " · 不到 1 分鐘"
    assert status_suffix(one, 1) == " · 已讀完"
    assert format_minutes(0.5) == "1 分鐘"
    assert format_minutes(0.49) == "不到 1 分鐘"

    hyphen = estimate_reading_time("well-known it's 2026")
    assert hyphen.words == 3 and hyphen.cjk_chars == 0

    fenced = "Intro word.\n\n```\n" + " ".join(["code"] * 500) + "\n```\n"
    assert estimate_reading_time(fenced).words == 2
    linked = estimate_reading_time("See https://example.com/a/b/c for context.")
    assert linked.words == 3
    matter = estimate_reading_time("---\ntags: [a, b]\n---\n\nHello\n")
    assert matter.words == 1 and matter.cjk_chars == 0


def test_remaining_time_clamps_bad_progress():
    estimate = estimate_reading_time(" ".join(["word"] * 200))
    assert remaining_minutes(estimate, 0) == pytest.approx(1.0)
    assert remaining_minutes(estimate, 2) == 0
    assert remaining_minutes(estimate, float("nan")) == pytest.approx(1.0)
    assert status_suffix(estimate, float("inf")) == " · 約 1 分鐘 · 剩餘 1 分鐘"
    assert status_suffix(estimate, 2).endswith("已讀完")


# --- persisted reading position --------------------------------------------


def test_settings_round_trip_matches_signature_and_drops_corrupt_entries(tmp_path):
    settings = _ini(tmp_path / "positions.ini")
    anchor = {"line": 8, "offset": -3}
    signature = ("/docs/筆記.md", 11, 22, 3, 4)
    remember_reading_position("/docs/筆記.md", signature, 1800, anchor, settings)
    loaded = load_reading_position("/docs/筆記.md", settings)
    assert loaded == (signature, 1800, {"line": 8, "offset": -3.0})
    assert load_reading_position("/docs/missing.md", settings) is None

    settings.setValue("markdown_reading_positions", "{")
    assert load_reading_positions(settings) == OrderedDict()
    settings.setValue(
        "markdown_reading_positions",
        '{"ok": {"signature": ["a.md", 1], "scroll": 4, "anchor": null},'
        '"": {"signature": ["x"], "scroll": 1},'
        '"bad": {"signature": [true], "scroll": 1},'
        '"nan": {"signature": ["a.md", 1], "scroll": 2, "anchor": {"line": 1, "offset": "nope"}},'
        '"neg": {"signature": ["a.md", 1], "scroll": -1}}',
    )
    positions = load_reading_positions(settings)
    assert list(positions) == ["ok"]
    assert positions["ok"][1] == 4 and positions["ok"][2] is None


def test_position_cap_refreshes_order_and_rename_migrates(tmp_path):
    settings = _ini(tmp_path / "cap.ini")
    for index in range(MARKDOWN_READING_POSITIONS_LIMIT + 3):
        remember_reading_position(
            f"/notes/{index}.md", (f"/notes/{index}.md", index), index, None, settings
        )
    positions = load_reading_positions(settings)
    assert len(positions) == MARKDOWN_READING_POSITIONS_LIMIT
    assert "/notes/0.md" not in positions
    assert "/notes/3.md" in positions
    remember_reading_position("/notes/3.md", ("/notes/3.md", 99), 50, _ANCHOR, settings)
    refreshed = load_reading_positions(settings)
    assert next(reversed(refreshed)) == "/notes/3.md"
    assert refreshed["/notes/3.md"][0] == ("/notes/3.md", 99)

    migrate_reading_positions({"/notes/3.md": "/moved/3.md", "/absent.md": "/nope.md"}, settings)
    migrated = load_reading_positions(settings)
    assert "/notes/3.md" not in migrated
    assert migrated["/moved/3.md"][1] == 50


def test_restore_uses_signature_anchor_and_explicit_bookmark_arm():
    remembered = (_SIGNATURE, 900, _ANCHOR)
    assert resolve_restore(_SIGNATURE, None, remembered) == (900, _ANCHOR)
    assert resolve_restore(_SIGNATURE, 901, remembered) == (901, _ANCHOR)
    assert resolve_restore(_SIGNATURE, 910, remembered) == (910, None)
    edited = ("/library/note.md", 99, 20, 1, 2)
    assert resolve_restore(edited, None, remembered) == (None, None)

    armed = (1200, {"line": 3, "offset": 1}, _SIGNATURE)
    assert resolve_restore(_SIGNATURE, None, remembered, armed) == (
        1200,
        {"line": 3, "offset": 1.0},
    )
    assert resolve_restore(edited, None, None, armed) == (1200, None)


def test_renderer_memory_persists_and_reloads_without_a_scroll(tmp_path):
    settings = _ini(tmp_path / "renderer.ini")
    path = tmp_path / "chapter.md"
    signature = (str(path), 7, 80, 1, 9)
    view = SimpleNamespace(
        _loaded_markdown_generation=4,
        _render_generation=4,
        _current_path=path,
        _scroll_anchor={"line": 15, "offset": -6},
        _document_signature=signature,
        _scroll_y=430,
        _reading_positions=OrderedDict(),
        _armed_reading_restore=None,
        _pending_reading_anchor=None,
        _persist_reading_position=lambda *args: remember_reading_position(
            *args, settings=settings
        ),
        _load_reading_position=lambda key: load_reading_position(key, settings),
    )
    RendererView._remember_reading_position(view)
    assert view._reading_positions[str(path)][1] == 430

    restored = SimpleNamespace(
        _reading_positions=OrderedDict(),
        _load_reading_position=view._load_reading_position,
        _document_signature=signature,
        _armed_reading_restore=None,
        _pending_reading_anchor=None,
    )
    chosen = RendererView._prepare_reading_restore(restored, path, None)
    assert chosen == 430
    assert restored._pending_reading_anchor == {"line": 15, "offset": -6.0}

    restored._document_signature = (str(path), 8, 80, 1, 9)
    restored._armed_reading_restore = None
    assert RendererView._prepare_reading_restore(restored, path, None) is None
    assert restored._pending_reading_anchor is None


# --- navigation history -----------------------------------------------------


def test_history_back_forward_truncates_and_skips_duplicates():
    history = NavigationHistory(limit=3)
    first, second, third, fourth = (
        _location("/a.md", position=10),
        _location("/b.md", position=20),
        _location("/a.md", position=400),
        _location("/c.md", position=5),
    )
    history.record(None)
    history.record(first)
    history.record(Location("/a.md", "markdown", 12))
    assert history.back == [first]
    assert history.retreat(second) == first
    assert history.can_forward()
    assert history.advance(first) == second
    assert not history.can_forward()

    history.record(second)
    history.record(third)
    assert history.retreat(fourth) == third
    history.record(fourth)
    assert history.forward == []
    assert [item.path for item in history.back] == ["/a.md", "/b.md", "/c.md"]
    assert history.retreat(None) == fourth
    assert history.advance(None) is None
    assert not history.can_forward()


def test_history_limit_pdf_pages_and_scroll_tolerance():
    history = NavigationHistory(limit=2)
    history.record(_location("/a.md", "pdf", 1))
    history.record(_location("/a.md", "pdf", 1))
    history.record(_location("/a.md", "pdf", 2))
    history.record(_location("/b.md", "pdf", 0))
    assert [(item.path, item.position) for item in history.back] == [
        ("/a.md", 2),
        ("/b.md", 0),
    ]
    near = _location("/a.md", position=100)
    history.record(near)
    history.record(_location("/a.md", position=102))
    assert history.back[-1] == near
    history.record(_location("/a.md", position=103))
    assert history.back[-1].position == 103
    assert history.retreat(_location("/a.md", position=0)) is not None
    assert history.advance(Location("", "markdown", 0)) is not None


# --- bookmarks --------------------------------------------------------------


def test_bookmark_crud_persists_and_builds_jump_fragments(tmp_path):
    settings = _ini(tmp_path / "marks.ini")
    store = BookmarkStore(settings)
    path = str(tmp_path / "章節.md")
    created = new_bookmark(
        path=path,
        kind="markdown",
        name="  自訂 名稱 ",
        scroll_y=640,
        anchor={"line": 9, "offset": -2},
        signature=_SIGNATURE,
        heading="自訂",
        bookmark_id="mark-1",
    )
    assert created is not None
    assert store.add(created) is not None
    assert store.add(created) is None
    pdf = new_bookmark(
        path=str(tmp_path / "book.pdf"),
        kind="pdf",
        name="圖",
        page=3,
        bookmark_id="pdf",
    )
    assert pdf is not None and store.add(pdf) is not None
    assert store.rename("mark-1", "  新名稱  ") is not None
    assert store.rename("missing", "x") is None
    assert store.rename("mark-1", "   ") is None

    reloaded = BookmarkStore(settings)
    assert [mark.name for mark in reloaded.items] == ["新名稱", "圖"]
    mark = reloaded.get("mark-1")
    assert mark is not None
    assert mark.fragment() == "scroll=640"
    assert mark.anchor() == {"line": 9, "offset": -2.0}
    assert mark.signature == _SIGNATURE
    assert reloaded.get("pdf").fragment() == "page=4"
    assert reloaded.delete("mark-1") is True
    assert reloaded.delete("mark-1") is False
    assert BookmarkStore(settings).items[0].id == "pdf"


def test_bookmark_names_corrupt_payloads_and_cap(tmp_path):
    assert default_bookmark_name("  第二章  ", "/notes/a.md") == "第二章"
    assert default_bookmark_name("", str(tmp_path / "筆記.md")) == "筆記"
    assert default_bookmark_name("", "") == "書籤"
    settings = _ini(tmp_path / "bad-marks.ini")
    settings.setValue("reading_bookmarks", "not-json")
    assert BookmarkStore(settings).items == []
    settings.setValue(
        "reading_bookmarks",
        '[{"id": "ok", "path": "/a.md", "name": "甲", "kind": "markdown", "scroll": 1},'
        '{"id": "", "path": "/a.md", "name": "乙", "kind": "markdown"},'
        '{"name": "丙"}]',
    )
    assert [mark.id for mark in BookmarkStore(settings).items] == ["ok"]

    capped = BookmarkStore(settings, limit=2)
    for index in range(4):
        mark = new_bookmark(
            path=f"/n/{index}.md",
            kind="text",
            name=f"n{index}",
            bookmark_id=f"id-{index}",
        )
        assert mark is not None
        capped.add(mark)
    assert [mark.id for mark in capped.items] == ["id-2", "id-3"]
    assert new_bookmark(path="", kind="markdown", name="x") is None
    assert READING_BOOKMARKS_LIMIT == 200


_UNSAFE_BOOKMARK_PATHS = (
    r"\\host\share\note.md",
    "//host/share/note.md",
    r"\\?\UNC\host\share\note.md",
    r"\\.\UNC\host\share\note.md",
    "//./UNC/host/share/note.md",
    "//?/UNC/host/share/note.md",
    r"\\?\C:\note.md",
    r"\\.\pipe\note.md",
    r"%5C%5Chost%5Cshare%5Cnote.md",
)


def test_bookmark_store_skips_unc_and_device_paths(tmp_path):
    settings = _ini(tmp_path / "unc-marks.ini")
    local = r"C:\notes\local.md"
    payload = [{
        "id": "ok",
        "path": local,
        "name": "本地",
        "kind": "markdown",
        "scroll": 4,
    }]
    for index, path in enumerate(_UNSAFE_BOOKMARK_PATHS):
        payload.append({
            "id": f"bad-{index}",
            "path": path,
            "name": "惡意",
            "kind": "markdown",
            "scroll": 1,
        })
    settings.setValue("reading_bookmarks", json.dumps(payload, ensure_ascii=False))
    loaded = BookmarkStore(settings)
    assert [mark.id for mark in loaded.items] == ["ok"]
    assert loaded.items[0].path == local
    for path in _UNSAFE_BOOKMARK_PATHS:
        assert is_unsafe_bookmark_path(path)
        assert new_bookmark(path=path, kind="markdown", name="遠端") is None
        assert loaded.add(Bookmark(
            id="hand", path=path, name="手造", kind="markdown",
        )) is None
    assert [mark.id for mark in BookmarkStore(settings).items] == ["ok"]


def test_bookmark_migration_drops_unc_targets(tmp_path):
    settings = _ini(tmp_path / "unc-move.ini")
    store = BookmarkStore(settings)
    mark = new_bookmark(path="/old/a.md", kind="markdown", name="甲", bookmark_id="a")
    assert mark is not None and store.add(mark)
    migrate_reading_bookmarks({"/old/a.md": r"\\host\share\a.md"}, settings)
    assert BookmarkStore(settings).items == []


def test_bookmark_rename_migration_skips_invalid_targets(tmp_path):
    settings = _ini(tmp_path / "move.ini")
    store = BookmarkStore(settings)
    mark = new_bookmark(path="/old/a.md", kind="markdown", name="甲", bookmark_id="a")
    assert mark is not None and store.add(mark)
    migrate_reading_bookmarks({"/old/a.md": "/new/a.md", "/missing": "/x"}, settings)
    moved = BookmarkStore(settings)
    assert moved.items[0].path == "/new/a.md"
    migrate_reading_bookmarks({"/new/a.md": ""}, settings)
    assert BookmarkStore(settings).items == []


# --- shortcuts and thin window delegation ----------------------------------


def test_alt_arrow_history_shortcuts_do_not_conflict():
    back = shortcut_by_id("reading.history_back")
    forward = shortcut_by_id("reading.history_forward")
    assert back.sequences == ("Alt+Left",)
    assert forward.sequences == ("Alt+Right",)
    assert back.handler == "_reading_history_back"
    assert forward.handler == "_reading_history_forward"
    assert callable(getattr(MainWindow, back.handler))
    assert callable(getattr(MainWindow, forward.handler))
    sequences = [sequence for spec in WINDOW_SHORTCUTS for sequence in spec.sequences]
    assert sequences.count("Alt+Left") == 1
    assert sequences.count("Alt+Right") == 1
    assert find_shortcut_conflicts(WINDOW_SHORTCUTS) == []


def test_window_history_hooks_skip_restore_and_replay():
    notes = []
    tools = SimpleNamespace(
        replaying=False,
        note_departure=lambda: notes.append("note"),
        go_back=lambda: notes.append("back"),
        go_forward=lambda: notes.append("forward"),
    )
    window = SimpleNamespace(
        _restoring_session=False,
        _reading_tools=tools,
        _pdf_view=SimpleNamespace(jump_to_page=lambda page: notes.append(("pdf", page))),
        _renderer=SimpleNamespace(scroll_to=lambda anchor: notes.append(("md", anchor))),
    )
    window._note_reading_departure = lambda: MainWindow._note_reading_departure(window)
    MainWindow._scroll_to_anchor(window, "intro")
    MainWindow._reading_history_back(window)
    MainWindow._reading_history_forward(window)
    window._restoring_session = True
    MainWindow._note_reading_departure(window)
    window._restoring_session = False
    tools.replaying = True
    MainWindow._scroll_to_anchor(window, 4)
    assert notes == ["note", ("md", "intro"), "back", "forward", ("pdf", 4)]


# --- reading tools UI -------------------------------------------------------


class _Renderer(QObject):
    active_anchor_changed = Signal(str)
    reading_progress_changed = Signal(float)

    def __init__(self):
        super().__init__()
        self._scroll_y = 0
        self._current_anchor = ""
        self._scroll_anchor = None
        self._document_signature = None
        self.armed = None
        self.scrolled = None

    def scroll_y(self):
        return self._scroll_y

    def scroll_to(self, target):
        self.scrolled = target

    def arm_reading_restore(self, scroll_y, anchor=None, signature=None):
        self.armed = (scroll_y, anchor, signature)


class _Pdf(QObject):
    page_changed = Signal(int)

    def current_page(self):
        return 2

    def page_count(self):
        return 5


class _Toc(QObject):
    entries_changed = Signal(object)

    def __init__(self):
        super().__init__()
        self._entries = [(1, "引言", "intro")]

    def entries(self):
        return list(self._entries)


class _Host(QMainWindow):
    def __init__(self, settings: QSettings):
        super().__init__()
        self._theme = LIGHT
        self._current_file = None
        self._current_kind = ""
        self._edit_mode = False
        self._tab_state = {}
        self._renderer = _Renderer()
        self._pdf_view = _Pdf()
        self._panel = SimpleNamespace(toc=_Toc())
        self._properties_dock = QDockWidget("屬性", self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self._properties_dock)
        self._view_menu = QMenu(self)
        self.opened = []
        self._tools = ReadingTools(self, settings)

    def _open_document_target(self, path, fragment):
        self.opened.append((path, fragment))

    def _scroll_to_anchor(self, target):
        self._tools.note_departure()
        self._renderer.scroll_to(target)


def test_status_shows_remaining_time_and_prefers_editor_document(qapp, tmp_path):
    path = tmp_path / "mixed.md"
    path.write_text(" ".join(["disk"] * 200), encoding="utf-8")
    settings = _ini(tmp_path / "ui.ini")
    host = _Host(settings)
    document = SimpleNamespace(text="字" * 800, revision_value=3)

    def to_plain_text():
        return document.text

    document.toPlainText = to_plain_text
    document.revision = lambda: document.revision_value
    host._tab_state[str(path)] = {"editor_document": document}
    host._current_file = path
    host._current_kind = "markdown"
    host._tools.sync_status()
    host._tools._active_heading = "很長的章節標題" * 12
    host._tools._reading_ratio = 0.25
    host._tools.sync_status()
    tip = host._tools.status.toolTip()
    assert tip.startswith("閱讀 25% · ")
    assert "很長的章節標題" in tip
    assert tip.endswith(" · 約 2 分鐘 · 剩餘 2 分鐘")
    assert "剩餘 2 分鐘" in host._tools.status.text()
    assert document.text == "字" * 800

    host._tools._progress_changed(1)
    assert host._tools.status.toolTip().endswith("已讀完")
    host._current_kind = "pdf"
    host._tools.sync_status()
    assert "第 3 / 5 頁" in host._tools.status.toolTip()
    assert "分鐘" not in host._tools.status.toolTip()
    qapp.processEvents()


def test_history_buttons_and_bookmarks_round_trip_from_the_panel(qapp, tmp_path, monkeypatch):
    first = tmp_path / "first.md"
    second = tmp_path / "second.md"
    first.write_text("# First\n\nHello\n", encoding="utf-8")
    second.write_text("# Second\n\n" + " ".join(["word"] * 40), encoding="utf-8")
    settings = _ini(tmp_path / "panel.ini")
    host = _Host(settings)
    tools = host._tools
    back = host.findChild(QPushButton, "readingHistoryBack")
    forward = host.findChild(QPushButton, "readingHistoryForward")
    assert back is not None and forward is not None
    assert not back.isEnabled() and not forward.isEnabled()

    host._current_file = first
    host._current_kind = "markdown"
    host._renderer._scroll_y = 120
    host._renderer._scroll_anchor = {"line": 4, "offset": -1}
    host._renderer._document_signature = (str(first), 1, 2)
    tools._active_heading = "First"
    tools.note_departure()
    host._current_file = second
    host._renderer._scroll_y = 30
    assert back.isEnabled() and not forward.isEnabled()
    back.click()
    assert host.opened[-1] == (str(first), "scroll=120")
    assert forward.isEnabled()
    forward.click()
    assert host.opened[-1] == (str(second), "scroll=30")

    host._current_file = first
    host._renderer._scroll_y = 120
    stored = tools.add_bookmark("重點")
    assert stored is not None
    assert tools.bookmark_list.count() == 1
    tools.jump_to_bookmark(stored)
    assert host.opened[-1] == (str(first), "scroll=120")
    assert host._renderer.armed[0] == 120
    assert host._renderer.armed[1] == {"line": 4, "offset": -1.0}
    assert tools.rename_bookmark(stored.id, "改名")
    assert tools.bookmark_list.item(0).text().startswith("改名")
    assert BookmarkStore(settings).get(stored.id).name == "改名"
    delete = host.findChild(QPushButton, "readingBookmarkDelete")
    tools.bookmark_list.setCurrentRow(0)
    delete.click()
    assert tools.bookmark_list.count() == 0
    assert BookmarkStore(settings).items == []

    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("", False))
    assert tools.add_bookmark() is None
    qapp.processEvents()


def test_opening_a_bookmark_refuses_unc_and_device_paths(qapp, tmp_path):
    settings = _ini(tmp_path / "unc-open.ini")
    host = _Host(settings)
    messages: list[str] = []
    host.statusBar().showMessage = lambda text, timeout=0: messages.append(text)
    host._open_reading_bookmark = (
        lambda path, kind, position: MainWindow._open_reading_bookmark(
            host, path, kind, position
        )
    )
    host._tab_state[r"\\host\share\note.md"] = {"scroll": 3}
    for path in _UNSAFE_BOOKMARK_PATHS:
        mark = Bookmark(id="bad", path=path, name="惡意", kind="markdown", scroll_y=80)
        host._tools.jump_to_bookmark(mark)
        assert host.opened == []
        assert host._renderer.armed is None
    assert host._tab_state[r"\\host\share\note.md"]["scroll"] == 3
    assert messages[-1] == "無法開啟網路或裝置路徑。"

    host._current_file = r"\\host\share\note.md"
    host._current_kind = "markdown"
    assert host._tools.add_bookmark("遠端") is None
    assert BookmarkStore(settings).items == []
    assert messages[-1] == "無法為網路或裝置路徑加入書籤。"

    local = str(tmp_path / "local.md")
    opened: list = []
    window = SimpleNamespace(
        statusBar=lambda: SimpleNamespace(
            showMessage=lambda text, timeout=0: messages.append(text)
        ),
        _open_file=lambda path: opened.append(("file", path)),
        _open_document_target=lambda path, fragment: opened.append(("doc", path, fragment)),
    )
    assert MainWindow._open_reading_bookmark(
        window, r"\\?\UNC\host\share\note.md", "markdown", 8
    ) is False
    assert opened == []
    assert MainWindow._open_reading_bookmark(window, local, "markdown", 8) is True
    assert MainWindow._open_reading_bookmark(window, local, "pdf", 2) is True
    assert MainWindow._open_reading_bookmark(window, local, "text", 0) is True
    assert opened == [
        ("doc", local, "scroll=8"),
        ("doc", local, "page=3"),
        ("file", local),
    ]
