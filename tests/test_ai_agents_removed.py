"""Removed AI Agents / Watchdog UI must stay gone, including leftover settings."""

from PySide6.QtCore import QByteArray, QSettings, Qt
from PySide6.QtWidgets import QDockWidget, QPushButton

from app.shortcuts import ALL_SHORTCUTS, WINDOW_SHORTCUTS
from tests import test_window_integration as integration

_clean_settings = integration._clean_settings
_isolated_recovery_store = integration._isolated_recovery_store
_window_fakes = integration._window_fakes
make_window = integration.make_window

_REMOVED_MENU_SNIPPETS = (
    "AI Agents",
    "Agent 監看",
    "Watchdog",
    "只顯示 AI Agents",
)
_LEFTOVER_KEYS = {
    "watchdog/enabled": True,
    "watchdog/base_url": "http://127.0.0.1:8787",
    "watchdog/start_bat": r"C:\old\start.bat",
    "watchdog/autostart": True,
    "watchdog/toast_waiting": True,
    "watchdog/toast_stuck": True,
    "watchdog/last_toast": "old",
}


def _view_menu_texts(window):
    return [action.text() for action in window._view_menu.actions()]


def _assert_no_orphan_separators(window):
    separators = [action.isSeparator() for action in window._view_menu.actions()]
    assert separators[0] is False and separators[-1] is False
    assert not any(
        left and right for left, right in zip(separators, separators[1:])
    )


def test_removed_ai_agents_shortcut_is_not_registered():
    command_ids = {spec.command_id for spec in ALL_SHORTCUTS}
    assert "view.agents_only" not in command_ids
    sequences = {
        sequence
        for spec in WINDOW_SHORTCUTS
        for sequence in spec.sequences
    }
    assert "Ctrl+Alt+A" not in sequences
    assert all(spec.handler != "_toggle_agents_only" for spec in WINDOW_SHORTCUTS)


def test_window_has_no_ai_agents_entry_points(make_window):
    window = make_window()
    texts = _view_menu_texts(window)
    joined = "\n".join(texts)
    for snippet in _REMOVED_MENU_SNIPPETS:
        assert snippet not in joined
    _assert_no_orphan_separators(window)
    assert window.findChild(QPushButton, "agentToolbarButton") is None
    assert window.findChild(QDockWidget, "agentsDock") is None
    assert getattr(window, "_agent_toolbar_btn", None) is None
    assert getattr(window, "_agent_badge", None) is None
    assert getattr(window, "_agents_dock", None) is None
    status_texts = [
        widget.toolTip() + widget.text()
        for widget in window.statusBar().findChildren(QPushButton)
    ]
    assert all("AI Agent" not in text and "Watchdog" not in text for text in status_texts)


def test_leftover_watchdog_settings_and_dock_state_load_cleanly(
    make_window, tmp_path
):
    settings_path = tmp_path / "settings.ini"
    store = QSettings(str(settings_path), QSettings.Format.IniFormat)

    seed = make_window()
    seed.resize(1100, 720)
    geometry = seed.saveGeometry()
    leftover_dock = QDockWidget("AI Agents", seed)
    leftover_dock.setObjectName("agentsDock")
    seed.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, leftover_dock)
    leftover_state = seed.saveState()
    seed.removeDockWidget(leftover_dock)
    leftover_dock.deleteLater()

    store.setValue("geometry", geometry)
    store.setValue("windowState", leftover_state)
    for key, value in _LEFTOVER_KEYS.items():
        store.setValue(key, value)
    store.sync()

    window = make_window()
    window._restore_geometry()
    window.restoreState(QByteArray(leftover_state))
    texts = "\n".join(_view_menu_texts(window))
    for snippet in _REMOVED_MENU_SNIPPETS:
        assert snippet not in texts
    assert window.findChild(QDockWidget, "agentsDock") is None
    leftover = QSettings(str(settings_path), QSettings.Format.IniFormat)
    assert leftover.contains("watchdog/enabled")
