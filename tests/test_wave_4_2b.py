"""Wave 4.2B: reading list, unlinked mentions, and portal references."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QListWidget, QMainWindow, QPushButton

from app.accessibility import find_shortcut_conflicts
from app.backlinks_panel import BacklinksPanel
from app.compare_view import LIBRARY_CACHE_TTL_S, ComparePane, _library_markdown_files
from app.portal_refs import (
    PORTAL_MAX_FILE_BYTES,
    PortalStore,
    choose_portal_target,
    is_unsafe_portal_path,
    new_binding,
    parse_document_refs,
    resolve_document_ref,
    resolved_portal_path,
)
from app.reading_list import (
    ReadingListStore,
    is_unsafe_reading_list_path,
    migrate_reading_list,
)
from app.reading_position import (
    reading_progress_percent,
    remember_reading_position,
    remember_reading_progress,
)
from app.shortcuts import ALL_SHORTCUTS, WINDOW_SHORTCUTS
from app.unlinked_mentions import (
    UnlinkedMention,
    document_needles,
    find_unlinked_mentions_in_text,
    is_unsafe_mention_path,
    resolved_mention_path,
    scan_unlinked_mentions,
)
from app.window import MainWindow
from tests import test_compare_view as compare_tests
from tests import test_window_integration as integration

_clean_settings = integration._clean_settings
_isolated_recovery_store = integration._isolated_recovery_store
_window_fakes = integration._window_fakes
make_window = integration.make_window
md_files = integration.md_files
_patch_compare_views = compare_tests._patch_compare_views

_SIGNATURE = ("/library/note.md", 10, 20, 1, 2)
_UNSAFE_PATHS = (
    r"\\host\share\note.md",
    "//host/share/note.md",
    r"\\?\UNC\host\share\note.md",
    r"\\.\UNC\host\share\note.md",
    "//./UNC/host/share/note.md",
    "//?/UNC/host/share/note.md",
    r"\\?\C:\note.md",
    r"\\.\pipe\note.md",
)


def _ini(path: Path) -> QSettings:
    return QSettings(str(path), QSettings.Format.IniFormat)


# --- reading list -----------------------------------------------------------


def test_reading_list_persists_status_and_reuses_progress(tmp_path):
    settings = _ini(tmp_path / "list.ini")
    store = ReadingListStore(settings)
    note = str(tmp_path / "alpha.md")
    added = store.add(note, title="Alpha")
    assert added is not None and added.status == "queued"
    remember_reading_position(note, _SIGNATURE, 80, {"line": 4, "offset": 0.0}, settings)
    remember_reading_progress(note, 0.42, settings)
    assert store.progress_percent(note, settings=settings) == 42
    assert reading_progress_percent(note, live_ratio=0.8, settings=settings) == 80
    toggled = store.toggle_status(note)
    assert toggled is not None and toggled.status == "read"
    reloaded = ReadingListStore(settings)
    assert reloaded.get(note) is not None
    assert reloaded.get(note).status == "read"
    assert reloaded.progress_percent(note, settings=settings) == 42
    assert store.remove(note) is True
    assert ReadingListStore(settings).items == []


def test_reading_list_progress_falls_back_to_remembered_scroll(tmp_path):
    settings = _ini(tmp_path / "scroll.ini")
    note = str(tmp_path / "beta.md")
    remember_reading_position(note, _SIGNATURE, 12, None, settings)
    assert reading_progress_percent(note, settings=settings) == 1
    remember_reading_position(str(tmp_path / "zero.md"), _SIGNATURE, 0, None, settings)
    assert reading_progress_percent(str(tmp_path / "zero.md"), settings=settings) == 0


def test_reading_list_skips_unc_and_device_paths(tmp_path):
    settings = _ini(tmp_path / "unc-list.ini")
    local = str(tmp_path / "local.md")
    payload = [{"path": local, "status": "queued", "title": "本地"}]
    for path in _UNSAFE_PATHS:
        payload.append({"path": path, "status": "queued", "title": "遠端"})
        assert is_unsafe_reading_list_path(path)
    settings.setValue("reading_list", json.dumps(payload, ensure_ascii=False))
    loaded = ReadingListStore(settings)
    assert [item.path for item in loaded.items] == [local]
    for path in _UNSAFE_PATHS:
        assert loaded.add(path) is None
        assert loaded.remove(path) is False
        assert loaded.toggle_status(path) is None
    migrate_reading_list({local: r"\\host\share\local.md"}, settings)
    assert ReadingListStore(settings).items == []


def test_open_reading_list_item_refuses_unsafe_path_before_disk():
    opened = []
    window = SimpleNamespace(
        statusBar=lambda: SimpleNamespace(showMessage=lambda *_args: None),
        _open_file=lambda path: opened.append(path),
    )
    for path in _UNSAFE_PATHS:
        assert MainWindow._open_reading_list_item(window, path) is False
    assert opened == []
    assert MainWindow._open_reading_list_item(window, "/notes/safe.md") is True
    assert opened == ["/notes/safe.md"]


def test_reading_list_panel_buttons_round_trip(qapp, tmp_path):
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QDockWidget, QMenu

    from app.reading_tools import ReadingTools
    from app.theme import LIGHT

    class _Renderer(QObject):
        active_anchor_changed = Signal(str)
        reading_progress_changed = Signal(float)

        def scroll_y(self):
            return 0

    class _Pdf(QObject):
        page_changed = Signal(int)

        def current_page(self):
            return 0

        def page_count(self):
            return 0

    class _Toc(QObject):
        entries_changed = Signal(object)

        def entries(self):
            return []

    class _Host(QMainWindow):
        def __init__(self, settings):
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

        def _open_reading_list_item(self, path):
            self.opened.append(path)
            return True

        def _open_file(self, path):
            self.opened.append(path)

    note = tmp_path / "queued.md"
    note.write_text("# Queued\n", encoding="utf-8")
    settings = _ini(tmp_path / "panel-list.ini")
    host = _Host(settings)
    host._current_file = note
    host._current_kind = "markdown"
    add = host.findChild(QPushButton, "readingListAdd")
    toggle = host.findChild(QPushButton, "readingListToggle")
    remove = host.findChild(QPushButton, "readingListRemove")
    widget = host.findChild(QListWidget, "readingListWidget")
    assert add is not None and toggle is not None and remove is not None
    add.click()
    assert widget is not None and widget.count() == 1
    host._tools._progress_changed(0.5)
    assert "50%" in widget.item(0).text()
    widget.setCurrentRow(0)
    toggle.click()
    assert "已讀" in widget.item(0).text()
    widget.itemActivated.emit(widget.item(0))
    assert host.opened == [str(note)]
    remove.click()
    assert widget.count() == 0
    qapp.processEvents()


# --- unlinked mentions ------------------------------------------------------


def test_unlinked_mentions_ignore_wiki_and_markdown_links():
    text = (
        "# Other\n\n"
        "See Knowledge Graph in prose.\n"
        "Already linked [[Knowledge Graph]].\n"
        "Also [Knowledge Graph](graph.md).\n"
        "Alias [[Knowledge Graph|graph]].\n"
        "Code `Knowledge Graph` stays hidden.\n"
    )
    hits = find_unlinked_mentions_in_text(text, ("Knowledge Graph",))
    assert [line for line, _snippet, _needle in hits] == [3]
    chinese = "提到知識圖譜一次。\n已經連到 [[知識圖譜]]。\n"
    zh_hits = find_unlinked_mentions_in_text(chinese, ("知識圖譜",))
    assert [line for line, _snippet, _needle in zh_hits] == [1]


def test_document_needles_prefer_h1_then_stem(tmp_path):
    path = tmp_path / "graph-notes.md"
    path.write_text("# 知識圖譜\n\nbody\n", encoding="utf-8")
    assert document_needles(path) == ("知識圖譜", "graph-notes")
    bare = tmp_path / "OnlyStem.md"
    bare.write_text("no heading\n", encoding="utf-8")
    assert document_needles(bare) == ("OnlyStem",)


def test_scan_unlinked_mentions_skips_current_file_and_unsafe_roots(tmp_path):
    current = tmp_path / "Knowledge Graph.md"
    current.write_text("# Knowledge Graph\n", encoding="utf-8")
    mention = tmp_path / "notes.md"
    mention.write_text("Today I read Knowledge Graph again.\n", encoding="utf-8")
    linked = tmp_path / "linked.md"
    linked.write_text("See [[Knowledge Graph]].\n", encoding="utf-8")
    found = scan_unlinked_mentions(current, [tmp_path])
    assert [(Path(item.path).name, item.line) for item in found] == [("notes.md", 1)]
    assert scan_unlinked_mentions(r"\\host\share\Knowledge Graph.md", [tmp_path]) == []
    assert is_unsafe_mention_path("//host/share/notes.md")


def test_backlinks_panel_separates_linked_and_unlinked(qapp, tmp_path):
    opened = []
    mentions = []
    panel = BacklinksPanel(
        on_file_selected=lambda path: opened.append(path),
        on_mention_selected=lambda path, line: mentions.append((path, line)),
    )
    mention_file = tmp_path / "notes.md"
    mention_file.write_text("x\n", encoding="utf-8")
    mention_path = str(mention_file)
    panel.set_links(
        [],
        [UnlinkedMention(mention_path, 4, "plain mention", "Title")],
    )
    labels = [panel._list.item(i).text() for i in range(panel._list.count())]
    assert labels[0] == "已連結反向連結"
    assert "沒有反向連結" in labels
    assert "未連結提及" in labels
    mention_item = next(
        panel._list.item(i)
        for i in range(panel._list.count())
        if panel._list.item(i).data(Qt.ItemDataRole.UserRole) == "mention"
    )
    panel._on_clicked(mention_item)
    assert mentions == [(mention_path, 4)]
    assert opened == []
    qapp.processEvents()


def test_open_unlinked_mention_refuses_unsafe_path_before_disk():
    opened = []
    window = SimpleNamespace(
        statusBar=lambda: SimpleNamespace(showMessage=lambda *_args: None),
        _open_document_target=lambda path, fragment: opened.append((path, fragment)),
    )
    for path in _UNSAFE_PATHS:
        assert MainWindow._open_unlinked_mention(window, path, 3) is False
    assert opened == []
    assert MainWindow._open_unlinked_mention(window, "/notes/safe.md", 7) is True
    assert opened == [("/notes/safe.md", "line=7")]


# --- portal -----------------------------------------------------------------


def test_portal_mode_off_never_chooses_a_target(tmp_path):
    source = tmp_path / "main.md"
    source.write_text("# Intro\n\nSee [[Target#Def]].\n", encoding="utf-8")
    target = choose_portal_target(
        portal_enabled=False,
        current_path=str(source),
        current_anchor="intro",
        current_line=3,
        current_text=source.read_text(encoding="utf-8"),
        bindings=[],
        library_files=[],
    )
    assert target is None


def test_portal_follows_bindings_and_in_document_refs(tmp_path):
    source = tmp_path / "main.md"
    dest = tmp_path / "Target.md"
    source.write_text("# Intro\n\nSee [[Target#Definition]].\n\n[^n]: note\n", encoding="utf-8")
    dest.write_text("# Target\n\n## Definition\n\nBody\n", encoding="utf-8")
    binding = new_binding(
        source_path=str(source),
        target_path=str(dest),
        source_anchor="intro",
        source_line=1,
        target_anchor="Definition",
        target_line=3,
        binding_id="bind-1",
    )
    assert binding is not None
    jumped = choose_portal_target(
        portal_enabled=True,
        current_path=str(source),
        current_anchor="intro",
        current_line=1,
        current_text=source.read_text(encoding="utf-8"),
        bindings=[binding],
        library_files=[dest],
    )
    assert jumped is not None
    assert jumped.path == str(dest)
    assert jumped.reason == "binding"

    refs = parse_document_refs(source.read_text(encoding="utf-8"), around_line=3)
    wiki = next(ref for ref in refs if ref.kind == "wiki")
    resolved = resolve_document_ref(
        wiki,
        current_path=str(source),
        current_text=source.read_text(encoding="utf-8"),
        library_files=[dest],
    )
    assert resolved is not None
    assert Path(resolved.path).name == "Target.md"
    assert resolved.line == 3

    followed = choose_portal_target(
        portal_enabled=True,
        current_path=str(source),
        current_anchor="",
        current_line=3,
        current_text=source.read_text(encoding="utf-8"),
        bindings=[],
        library_files=[dest],
    )
    assert followed is not None
    assert Path(followed.path).name == "Target.md"


def test_portal_store_rejects_unsafe_paths_and_persists(tmp_path):
    settings = _ini(tmp_path / "portal.ini")
    store = PortalStore(settings)
    local = str(tmp_path / "a.md")
    other = str(tmp_path / "b.md")
    stored = store.add(
        new_binding(source_path=local, target_path=other, source_anchor="h", binding_id="p1")
    )
    assert stored is not None
    assert PortalStore(settings).items[0].id == "p1"
    for path in _UNSAFE_PATHS:
        assert is_unsafe_portal_path(path)
        assert new_binding(source_path=path, target_path=other) is None
        assert new_binding(source_path=local, target_path=path) is None
    assert store.delete("p1") is True
    assert PortalStore(settings).items == []


def test_compare_portal_toggle_jumps_only_when_enabled(
    make_window, md_files, monkeypatch, qapp, tmp_path
):
    _patch_compare_views(monkeypatch)
    window = make_window()
    first, second = md_files
    second.write_text("# Second\n\n## Target\n\nSee me\n", encoding="utf-8")
    first.write_text("# First\n\nJump to [[second#Target]].\n", encoding="utf-8")
    window.open_path(str(first))
    window._toggle_compare_pane()
    qapp.processEvents()
    pane = window._compare_pane
    assert isinstance(pane, ComparePane)
    pane.open_path(str(second))
    qapp.processEvents()
    renderer = pane.renderer_view
    assert renderer is not None
    window._renderer._current_anchor = ""
    window._renderer._scroll_anchor = {"line": 3, "offset": 0.0}

    pane.set_portal_mode(False)
    pane._portal_tick()
    assert pane.last_portal_target is None
    assert getattr(renderer, "queued_source_line", None) in (None, 0)

    pane.set_portal_mode(True)
    pane._portal_tick()
    qapp.processEvents()
    assert pane.portal_mode_enabled is True
    assert pane.last_portal_target is not None
    assert Path(pane.last_portal_target.path).name == "second.md"
    previous = pane.last_portal_target
    pane.set_portal_mode(False)
    pane._portal_tick()
    assert pane.last_portal_target is None
    assert previous is not None
    qapp.processEvents()


def test_portal_refuses_paths_outside_library_roots(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    current = vault / "note.md"
    outside = tmp_path / "secret.md"
    current.write_text("# Note\n\nSee [secret](../secret.md).\n", encoding="utf-8")
    outside.write_text("# Secret\n\nHidden\n", encoding="utf-8")
    refs = parse_document_refs(current.read_text(encoding="utf-8"), around_line=3)
    markdown = next(ref for ref in refs if ref.kind == "markdown")
    resolved = resolve_document_ref(
        markdown,
        current_path=str(current),
        current_text=current.read_text(encoding="utf-8"),
        library_files=[outside],
        library_roots=[vault],
    )
    assert resolved is None
    inside = vault / "secret.md"
    inside.write_text("# Secret\n\nVisible\n", encoding="utf-8")
    allowed = resolve_document_ref(
        markdown.__class__("markdown", "secret.md", "secret.md", "", 3),
        current_path=str(current),
        current_text="# Note\n\nSee [secret](secret.md).\n",
        library_files=[inside],
        library_roots=[vault],
    )
    assert allowed is not None
    assert Path(allowed.path).name == "secret.md"


def test_portal_read_respects_size_limit(tmp_path):
    from app.portal_refs import _read_if_needed

    note = tmp_path / "big.md"
    note.write_bytes(b"# Title\n" + b"x" * (PORTAL_MAX_FILE_BYTES + 8))
    assert _read_if_needed(str(note), None, [tmp_path]) == ""
    small = tmp_path / "small.md"
    small.write_text("# Title\n\nBody\n", encoding="utf-8")
    assert "# Title" in _read_if_needed(str(small), None, [tmp_path])


def test_portal_and_mentions_recheck_unc_after_resolve(tmp_path, monkeypatch):
    note = tmp_path / "note.md"
    note.write_text("# Note\n", encoding="utf-8")
    real_resolve = Path.resolve

    def fake_resolve(self, *args, **kwargs):
        if Path(self).name == "note.md":
            return Path(r"\\host\share\note.md")
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", fake_resolve)
    assert resolved_portal_path(note) is None
    assert resolved_mention_path(note) is None
    assert scan_unlinked_mentions(note, [tmp_path]) == []


def test_portal_tick_library_cache_and_file_limit(tmp_path, monkeypatch):
    for index in range(5):
        (tmp_path / f"n{index}.md").write_text(f"# N{index}\n", encoding="utf-8")
    window = SimpleNamespace(_link_roots=lambda: [tmp_path])
    walks = {"count": 0}
    real_walk = __import__("os").walk

    def counting_walk(*args, **kwargs):
        walks["count"] += 1
        return real_walk(*args, **kwargs)

    monkeypatch.setattr("app.compare_view.os.walk", counting_walk)
    cache: dict[str, object] = {}
    first = _library_markdown_files(window, cache=cache, now=10.0, limit=3)
    second = _library_markdown_files(
        window, cache=cache, now=10.0 + LIBRARY_CACHE_TTL_S / 2, limit=3
    )
    assert len(first) == 3
    assert first == second
    assert walks["count"] == 1
    third = _library_markdown_files(
        window, cache=cache, now=10.0 + LIBRARY_CACHE_TTL_S + 0.1, limit=3
    )
    assert len(third) == 3
    assert walks["count"] == 2


def test_wave_4_2c_shortcuts_do_not_conflict_after_merge():
    sequences = {
        sequence
        for spec in WINDOW_SHORTCUTS
        for sequence in spec.sequences
    }
    assert {"Ctrl+Alt+B", "Ctrl+Alt+M", "Ctrl+Alt+E", "Ctrl+Alt+Shift+E"} <= sequences
    assert find_shortcut_conflicts(WINDOW_SHORTCUTS) == []
    assert find_shortcut_conflicts(ALL_SHORTCUTS) == []
