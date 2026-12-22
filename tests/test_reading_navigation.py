"""Shortcuts for heading jump and reading focus stay beside Ctrl+Alt+F and TTS."""

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu

from app.accessibility import find_shortcut_conflicts
from app.command_palette import action_entries
from app.reading_navigation import toggle_reading_focus
from app.shortcuts import WINDOW_SHORTCUTS, shortcut_by_id
from app.window import MainWindow


class _Status:
    def __init__(self):
        self.messages = []

    def showMessage(self, text, timeout=0):
        self.messages.append((text, timeout))


class _Renderer:
    def __init__(self):
        self.values = []

    def set_reading_focus(self, enabled):
        self.values.append(enabled)


class _Window:
    def __init__(self):
        self._reading_focus_enabled = False
        self._workspace_focused = False
        self._renderer = _Renderer()
        self._status = _Status()
        self._reading_focus_action = None

    def statusBar(self):
        return self._status


def test_shortcuts_do_not_conflict_with_workspace_focus():
    heading = shortcut_by_id("nav.heading_jump")
    reading = shortcut_by_id("view.reading_focus")
    workspace = shortcut_by_id("view.focus")
    assert heading.sequences == ("Ctrl+Shift+O",)
    assert heading.handler == "_show_heading_jump"
    assert reading.sequences == ("Ctrl+Alt+G",)
    assert reading.handler == "_toggle_reading_focus"
    assert workspace.sequences == ("Ctrl+Alt+F",)
    assert workspace.handler == "_toggle_focus_workspace"
    assert reading.handler != workspace.handler
    assert callable(getattr(MainWindow, heading.handler))
    assert callable(getattr(MainWindow, reading.handler))

    registered = [sequence for spec in WINDOW_SHORTCUTS for sequence in spec.sequences]
    assert registered.count("Ctrl+Shift+O") == 1
    assert registered.count("Ctrl+Alt+G") == 1
    assert registered.count("Ctrl+Alt+R") == 1
    assert registered.count("Ctrl+Alt+F") == 1
    assert shortcut_by_id("speech.toggle").sequences == ("Ctrl+Alt+R",)
    assert find_shortcut_conflicts(WINDOW_SHORTCUTS) == []


def test_palette_can_see_the_registered_view_commands(qapp):
    menu = QMenu("檢視")
    jump = QAction("跳至標題…\tCtrl+Shift+O", menu)
    jump.setData("nav.heading_jump")
    focus = QAction("閱讀段落聚焦\tCtrl+Alt+G", menu)
    focus.setData("view.reading_focus")
    focus.setCheckable(True)
    menu.addAction(jump)
    menu.addAction(focus)
    labels = [label for label, _action in action_entries([menu])]
    assert any(label.endswith("跳至標題…") for label in labels)
    assert any(label.endswith("閱讀段落聚焦") for label in labels)
    menu_source = (
        __import__("pathlib").Path(__file__).resolve().parents[1] / "app" / "menu_flow.py"
    ).read_text(encoding="utf-8")
    assert 'command_act("nav.heading_jump", "跳至標題…")' in menu_source
    assert 'command_act("view.reading_focus", "閱讀段落聚焦")' in menu_source


def test_reading_focus_toggle_is_independent_and_not_persisted(qapp):
    window = _Window()
    action = QAction("閱讀段落聚焦", None)
    action.setCheckable(True)
    window._reading_focus_action = action

    def on_triggered(checked=None):
        # Same contract as MainWindow._toggle_reading_focus: a missing
        # argument (the shortcut) flips; a bool is the menu's new state.
        toggle_reading_focus(window, checked)

    action.triggered.connect(on_triggered)
    action.trigger()
    assert window._reading_focus_enabled is True
    assert action.isChecked() is True
    assert window._renderer.values == [True]
    assert window._workspace_focused is False
    assert window._status.messages[-1][0] == "已開啟閱讀段落聚焦"

    toggle_reading_focus(window)
    assert window._reading_focus_enabled is False
    assert action.isChecked() is False
    assert window._renderer.values == [True, False]
    assert window._workspace_focused is False
    assert window._status.messages[-1][0] == "已關閉閱讀段落聚焦"

    action.trigger()
    assert window._reading_focus_enabled is True
    assert window._renderer.values[-1] is True
