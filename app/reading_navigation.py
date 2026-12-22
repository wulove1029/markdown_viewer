"""Heading jump and reading-focus toggles.

Both states live on the window for this process only. They are not written
to session settings, and reading focus does not touch the Ctrl+Alt+F
workspace-hiding mode.
"""

from __future__ import annotations

from PySide6.QtWidgets import QDialog

from .accessibility import exec_with_focus_restore
from .heading_jump import HeadingJumpDialog
from .theme import LIGHT


def show_heading_jump(window) -> None:
    """Open the heading palette and scroll with the existing anchor hook."""
    panel = getattr(window, "_panel", None)
    toc = getattr(panel, "toc", None)
    entries = list(toc.entries()) if toc is not None else []
    theme = getattr(window, "_theme", None) or LIGHT
    dialog = HeadingJumpDialog(entries, theme, window)
    if exec_with_focus_restore(dialog) != QDialog.DialogCode.Accepted:
        return
    anchor = dialog.selected_anchor()
    if anchor is None:
        return
    scroll = getattr(window, "_scroll_to_anchor", None)
    if scroll is not None:
        scroll(anchor)


def toggle_reading_focus(window, checked=None) -> bool:
    """Turn preview paragraph focus on or off.

    A bool *checked* comes from the checkable menu action (already toggled by
    Qt). ``None`` — the shortcut path — flips the current value. The
    workspace focus flag is left alone.
    """
    if isinstance(checked, bool):
        enabled = checked
    else:
        enabled = not bool(getattr(window, "_reading_focus_enabled", False))
    window._reading_focus_enabled = enabled
    action = getattr(window, "_reading_focus_action", None)
    if action is not None and action.isChecked() != enabled:
        action.blockSignals(True)
        action.setChecked(enabled)
        action.blockSignals(False)
    renderer = getattr(window, "_renderer", None)
    setter = getattr(renderer, "set_reading_focus", None)
    if setter is not None:
        setter(enabled)
    status = getattr(window, "statusBar", None)
    if callable(status):
        bar = status()
        if bar is not None:
            bar.showMessage(
                "已開啟閱讀段落聚焦" if enabled else "已關閉閱讀段落聚焦",
                3000,
            )
    return enabled
