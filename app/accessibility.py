"""Accessibility helpers: tab order, accessible names, focus management, WCAG contrast.

This module is the single place for every cross-cutting accessibility concern.
``app/window.py`` and dialogs call thin hooks defined here rather than
duplicating the logic.

Public API
----------
apply_main_window_tab_order(window)
    Call once after the main window's widgets are fully constructed.

set_accessible_names_main_window(window, locale)
    Apply localized accessibleName to every icon-only control in the main window.

set_accessible_names_shortcuts_dialog(dialog, locale)
    Apply accessibleName to the shortcuts dialog widgets.

FocusTrap
    Context manager / helper that records the previously focused widget and
    restores focus to it on ``release()``.  Used by Command Palette, Shortcuts
    dialog, Global Search/Replace, and Compare Pane.

wcag_contrast_ratio(fg, bg) -> float
    Compute WCAG 2.1 relative-luminance contrast ratio for two QColor values.

passes_wcag_aa(fg, bg, large_text=False) -> bool
    Return True if the contrast ratio meets WCAG AA (≥ 4.5:1 normal, ≥ 3:1 large).

audit_theme_contrast(theme) -> list[ContrastIssue]
    Return a list of colour pairs in the given Theme that fall below WCAG AA.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget

from .i18n import SUPPORTED_LANGUAGES, catalog_for, t

if TYPE_CHECKING:
    from .theme import Theme


# ---------------------------------------------------------------------------
# WCAG contrast helpers
# ---------------------------------------------------------------------------

def _linearise(c: float) -> float:
    """Apply the sRGB linearisation curve to a [0, 1] channel value."""
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _relative_luminance(color: QColor) -> float:
    """Return the WCAG 2.1 relative luminance of *color* (0 = black, 1 = white)."""
    r = _linearise(color.redF())
    g = _linearise(color.greenF())
    b = _linearise(color.blueF())
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def wcag_contrast_ratio(fg: QColor, bg: QColor) -> float:
    """Return the WCAG 2.1 contrast ratio between *fg* and *bg* (1.0 – 21.0)."""
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def passes_wcag_aa(fg: QColor, bg: QColor, *, large_text: bool = False) -> bool:
    """Return True if the colour pair meets WCAG AA requirements.

    Args:
        fg: Foreground colour.
        bg: Background colour.
        large_text: Use the relaxed 3:1 threshold for large text (≥18 pt or
            bold ≥14 pt).  Normal text requires ≥4.5:1.
    """
    threshold = 3.0 if large_text else 4.5
    return wcag_contrast_ratio(fg, bg) >= threshold


@dataclass(frozen=True)
class ContrastIssue:
    """A colour-pair that fails WCAG AA."""

    label: str
    fg_token: str
    bg_token: str
    fg_hex: str
    bg_hex: str
    ratio: float
    required: float

    def __str__(self) -> str:
        return (
            f"{self.label}: {self.fg_token} on {self.bg_token} "
            f"→ {self.ratio:.2f}:1 (need ≥{self.required:.1f}:1)"
        )


def audit_theme_contrast(theme: "Theme") -> list[ContrastIssue]:
    """Return colour pairs in *theme* that fall below WCAG AA.

    Checks the primary text/surface combinations that render the main UI text.
    Large-text pairs (headings, labels ≥18 pt) use the relaxed 3:1 threshold.

    Returns an empty list when every checked pair passes.
    """
    # (label, fg_attr, bg_attr, large_text)
    pairs: list[tuple[str, str, str, bool]] = [
        ("Primary text on surface", "text", "surface", False),
        ("Primary text on window", "text", "window", False),
        ("Primary text on surface_alt", "text", "surface_alt", False),
        ("Muted text on surface", "text_muted", "surface", False),
        ("Muted text on window", "text_muted", "window", False),
        ("Subtle text on surface", "text_subtle", "surface", False),
        ("Subtle text on window", "text_subtle", "window", False),
        ("Accent text on accent_soft", "text", "accent_soft", False),
        ("accent_text on accent", "accent_text", "accent", False),
    ]

    issues: list[ContrastIssue] = []
    for label, fg_attr, bg_attr, large in pairs:
        fg_hex: str = getattr(theme, fg_attr)
        bg_hex: str = getattr(theme, bg_attr)
        fg = QColor(fg_hex)
        bg = QColor(bg_hex)
        if not fg.isValid() or not bg.isValid():
            continue
        ratio = wcag_contrast_ratio(fg, bg)
        required = 3.0 if large else 4.5
        if ratio < required:
            issues.append(
                ContrastIssue(
                    label=label,
                    fg_token=fg_attr,
                    bg_token=bg_attr,
                    fg_hex=fg_hex,
                    bg_hex=bg_hex,
                    ratio=round(ratio, 2),
                    required=required,
                )
            )
    return issues


# ---------------------------------------------------------------------------
# Focus trap / restoration
# ---------------------------------------------------------------------------

class FocusTrap:
    """Record the focused widget and restore it when the overlay closes.

    Usage::

        trap = FocusTrap.capture()   # saves QApplication.focusWidget()
        ...                          # open dialog / palette / pane
        trap.release()               # restores focus to the saved widget

    ``release()`` is a no-op if the previously focused widget has been
    destroyed or is no longer visible/enabled.
    """

    def __init__(self, previous: QWidget | None) -> None:
        self._previous = previous

    @classmethod
    def capture(cls) -> "FocusTrap":
        """Capture the widget that currently has keyboard focus."""
        from PySide6.QtWidgets import QApplication
        return cls(QApplication.focusWidget())

    def release(self) -> None:
        """Restore focus to the previously focused widget if it still exists."""
        prev = self._previous
        if prev is None:
            return
        try:
            # shiboken6 raises RuntimeError when the C++ object is deleted.
            import shiboken6
            if not shiboken6.isValid(prev):
                return
        except Exception:
            pass
        if prev.isVisible() and prev.isEnabled():
            prev.setFocus(Qt.FocusReason.OtherFocusReason)


# ---------------------------------------------------------------------------
# Tab order
# ---------------------------------------------------------------------------

def apply_main_window_tab_order(window: QWidget) -> None:
    """Configure explicit tab order for the main window regions.

    Order: sidebar panel → tab bar → document area (renderer/editor) →
    status bar widgets.

    This is called once after the window layout is fully built.  Qt's default
    tab order is widget-creation order, which mixes toolbar and content in an
    unintuitive way for keyboard users.
    """
    # Gather widgets that exist and are focusable.
    candidates: list[QWidget] = []

    def _add(widget: QWidget | None) -> None:
        if widget is not None:
            candidates.append(widget)

    # Sidebar panel focus proxy (the file filter or the tree itself).
    panel = getattr(window, "_panel", None)
    if panel is not None:
        file_browser = getattr(panel, "file_browser", None)
        if file_browser is not None:
            filter_edit = getattr(file_browser, "_filter", None)
            _add(filter_edit)
            tree = getattr(file_browser, "_tree", None)
            _add(tree)

    # Tab bar.
    _add(getattr(window, "_tab_bar", None))

    # Document area: editor then renderer (renderer is WebEngine, seldom in
    # the native tab chain, but setting it up here documents intent).
    _add(getattr(window, "_editor", None))
    renderer = getattr(window, "_renderer", None)
    if renderer is not None:
        _add(renderer)

    # PDF view and the status bar close the chain. The compare pane, when it
    # exists as a QWidget, is inserted before the status bar.
    _add(getattr(window, "_pdf_view", None))
    _add(getattr(window, "_compare_pane", None))
    status = window.statusBar() if hasattr(window, "statusBar") else None
    _add(status)

    apply_widget_tab_order(*candidates)


def apply_widget_tab_order(*widgets: QWidget | None) -> None:
    """Set an explicit tab chain, skipping missing or non-widget entries.

    Dialogs (Settings, Shortcuts, Command Palette, Global Search) and the
    main window pass their focusable regions in visual order. Native file
    dialogs from ``QFileDialog.getSaveFileName`` keep the platform tab order.
    """
    previous: QWidget | None = None
    for widget in widgets:
        if not isinstance(widget, QWidget):
            continue
        if previous is not None:
            try:
                QWidget.setTabOrder(previous, widget)
            except Exception:
                pass
        previous = widget


def exec_with_focus_restore(dialog: QWidget) -> int:
    """Run a modal dialog and return keyboard focus to the widget that opened it.

    Qt usually restores focus after ``exec()``, but WebEngine and overlay
    panes can leave focus inside the closed dialog. Capturing before ``exec``
    and releasing after makes Esc / Cancel deterministic for the command
    palette, shortcuts dialog, and settings.
    """
    trap = FocusTrap.capture()
    try:
        return int(dialog.exec())  # type: ignore[attr-defined]
    finally:
        trap.release()


def cycle_main_window_focus(window: QWidget) -> None:
    """Move keyboard focus to the next main-window region (F6).

    The cycle is sidebar filter → tab bar → editor → status bar. It wraps,
    and it does not install an event filter, so focus can still leave the
    chain for a WebEngine pane or a newly opened compare surface.
    """
    from PySide6.QtWidgets import QApplication

    chain: list[QWidget] = []

    def _add(widget: QWidget | None) -> None:
        if isinstance(widget, QWidget):
            chain.append(widget)

    panel = getattr(window, "_panel", None)
    file_browser = getattr(panel, "file_browser", None) if panel is not None else None
    if file_browser is not None:
        _add(getattr(file_browser, "_filter", None))
    _add(getattr(window, "_tab_bar", None))
    _add(getattr(window, "_editor", None))
    status = window.statusBar() if hasattr(window, "statusBar") else None
    _add(status)
    if not chain:
        return

    current = QApplication.focusWidget()
    index = -1
    for position, widget in enumerate(chain):
        if current is widget or (
            current is not None and widget.isAncestorOf(current)
        ):
            index = position
            break
    chain[(index + 1) % len(chain)].setFocus(Qt.FocusReason.OtherFocusReason)


# ---------------------------------------------------------------------------
# AccessibleName helpers
# ---------------------------------------------------------------------------

def label(key: str, locale: str | None = None) -> str:
    """Return a catalog string, optionally for a specific language.

    ``t()`` always uses the active language. Accessibility tests pass
    ``zh-TW`` and ``en`` explicitly.
    """
    if locale is None:
        return t(key)
    table = catalog_for(locale)
    value = table.get(key)
    if value:
        return value
    return catalog_for("zh-TW").get(key, key)


def set_accessible_names_main_window(
    window: QWidget, locale: str = "zh-TW"
) -> None:
    """Apply localized accessibleName values to main window icon-only controls.

    Called once from ``MainWindow.__init__`` after ``_build_toolbar`` and
    related setup methods have run.  Silently skips any attribute that does
    not exist or is not a QWidget (future-proofing for partial builds in tests
    that use mock objects with ``__getattr__`` catch-alls).
    """
    _set(window, "_sidebar_btn", label("a11y.toolbar.sidebar_collapse", locale))
    _set(window, "_reload_btn", label("a11y.toolbar.reload", locale))
    _set(window, "_edit_btn", label("a11y.toolbar.edit_toggle", locale))
    _set(window, "_wysiwyg_btn", label("a11y.toolbar.wysiwyg_toggle", locale))
    _set(window, "_export_btn", label("a11y.toolbar.export", locale))
    _set(window, "_reading_mode_combo", label("a11y.toolbar.reading_mode", locale))
    reader = getattr(window, "_speech_reader", None)
    if reader is not None:
        play = getattr(reader, "play_button", None)
        stop = getattr(reader, "stop_button", None)
        rate = getattr(reader, "rate_button", None)
        if isinstance(play, QWidget):
            play.setAccessibleName(label("a11y.toolbar.speech_play", locale))
        if isinstance(stop, QWidget):
            stop.setAccessibleName(label("a11y.toolbar.speech_stop", locale))
        if isinstance(rate, QWidget):
            rate.setAccessibleName(label("a11y.toolbar.speech_rate", locale))

    # Tab bar.
    tab_bar = getattr(window, "_tab_bar", None)
    if isinstance(tab_bar, QWidget):
        tab_bar.setAccessibleName(label("a11y.tabbar", locale))

    # Sidebar file tree.
    panel = getattr(window, "_panel", None)
    if panel is not None:
        file_browser = getattr(panel, "file_browser", None)
        if file_browser is not None:
            tree = getattr(file_browser, "_tree", None)
            if isinstance(tree, QWidget):
                tree.setAccessibleName(label("a11y.sidebar.file_tree", locale))
            filter_edit = getattr(file_browser, "_filter", None)
            if isinstance(filter_edit, QWidget):
                filter_edit.setAccessibleName(label("a11y.sidebar.filter", locale))

    # Search/replace bar widgets.
    _set_child(window, "_search_bar", "_ed_find", label("a11y.search.find", locale))
    _set_child(window, "_search_bar", "_ed_replace", label("a11y.search.replace", locale))
    _set_child(window, "_editor_search_bar", "_ed_find",
               label("a11y.search.find", locale))
    _set_child(window, "_editor_search_bar", "_ed_replace",
               label("a11y.search.replace", locale))


def set_accessible_names_shortcuts_dialog(
    dialog: QWidget, locale: str = "zh-TW"
) -> None:
    """Apply accessibleName to shortcuts dialog interactive widgets."""
    dialog.setAccessibleName(label("a11y.shortcuts.dialog", locale))
    search = getattr(dialog, "_search", None)
    if isinstance(search, QWidget):
        search.setAccessibleName(label("a11y.shortcuts.search", locale))


def _set(parent: QWidget, attr: str, name: str) -> None:
    widget = getattr(parent, attr, None)
    if isinstance(widget, QWidget):
        widget.setAccessibleName(name)


def _set_child(parent: QWidget, bar_attr: str, child_attr: str, name: str) -> None:
    bar = getattr(parent, bar_attr, None)
    if bar is None:
        return
    child = getattr(bar, child_attr, None)
    if isinstance(child, QWidget):
        child.setAccessibleName(name)


# ---------------------------------------------------------------------------
# Shortcut conflict guard
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ShortcutConflict:
    """Two shortcuts sharing the same key sequence within the same scope."""

    sequence: str
    scope: str
    command_id_a: str
    command_id_b: str

    def __str__(self) -> str:
        return (
            f"Conflict: {self.sequence!r} in scope {self.scope!r} "
            f"→ {self.command_id_a} vs {self.command_id_b}"
        )


def find_shortcut_conflicts(
    specs: "tuple | list",
) -> list[ShortcutConflict]:
    """Return pairs of *specs* that share a key sequence within the same scope.

    Two shortcuts are considered conflicting when both their ``scope`` values
    are identical AND they share at least one normalised key sequence string.
    Context shortcuts with different scope values are intentionally allowed to
    reuse the same key (e.g. ``Enter`` in multiple widget-local contexts).

    Args:
        specs: An iterable of ``ShortcutSpec`` objects from ``app.shortcuts``.

    Returns:
        A (possibly empty) list of ``ShortcutConflict`` instances.
    """
    from PySide6.QtGui import QKeySequence

    # Build: scope → { normalised_sequence → command_id }
    seen: dict[str, dict[str, str]] = {}
    conflicts: list[ShortcutConflict] = []

    for spec in specs:
        scope = spec.scope
        scope_map = seen.setdefault(scope, {})
        for raw_seq in spec.sequences:
            norm = QKeySequence(raw_seq).toString(
                QKeySequence.SequenceFormat.PortableText
            )
            if not norm:
                norm = raw_seq  # keep raw for symbols like "/" that QKS may drop
            existing = scope_map.get(norm)
            if existing is not None and existing != spec.command_id:
                conflicts.append(
                    ShortcutConflict(
                        sequence=norm,
                        scope=scope,
                        command_id_a=existing,
                        command_id_b=spec.command_id,
                    )
                )
            else:
                scope_map[norm] = spec.command_id

    return conflicts


# ---------------------------------------------------------------------------
# i18n coverage check (used by scripts/check_i18n.py and test suite)
# ---------------------------------------------------------------------------

def missing_i18n_entries() -> list[tuple[str, str]]:
    """Return (key, locale) pairs missing from the i18n catalogs.

    An entry is considered missing when its value is absent or empty. Keys
    present in only one language are reported for the language that lacks them.
    """
    from .i18n import catalogs

    tables = catalogs()
    keys = set().union(*(set(table) for table in tables.values()))
    missing: list[tuple[str, str]] = []
    for key in sorted(keys):
        for locale in SUPPORTED_LANGUAGES:
            value = tables.get(locale, {}).get(key, "")
            if not str(value).strip():
                missing.append((key, locale))
    return missing
