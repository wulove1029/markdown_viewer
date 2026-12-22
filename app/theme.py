"""Theme tokens, SVG icons, and stylesheet helpers for the desktop UI."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from PySide6.QtCore import QByteArray, QEvent, QObject, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QMenu

ThemeName = Literal["light", "dark"]

TOOLBAR_HEIGHT = 56
HIT_TARGET = 44
PANEL_WIDTH = 280
UI_FONT_FAMILY = '"Segoe UI", "Microsoft JhengHei UI", "Noto Sans TC", sans-serif'
UI_FONT_SIZE = 14
CONTROL_RADIUS = 6
FOCUS_BORDER = 2
SPACING_UNIT = 4

# Static chevron assets used for the QComboBox drop-down arrow. Qt 6.11 QSS does
# not render ``data:`` URIs for the ``image`` property, so we reference bundled
# SVG files by path instead (the ``assets`` folder is shipped via the PyInstaller
# spec, resolving to ``<_MEIPASS>/assets`` in frozen builds). The stroke colour of
# each SVG mirrors the matching theme's ``text_muted`` so it stays visible on both
# light and dark surfaces.
_ASSETS_DIR = Path(__file__).parent.parent / "assets"


def _combo_arrow_url(theme: Theme) -> str:
    """Return a QSS-safe ``url()`` argument for the theme's chevron SVG.

    Uses forward slashes (required by Qt QSS on Windows) and an absolute path so
    the arrow resolves regardless of the process working directory.
    """
    return (_ASSETS_DIR / f"chevron-down-{theme.name}.svg").as_posix()


@dataclass(frozen=True)
class Theme:
    name: ThemeName
    window: str
    surface: str
    surface_alt: str
    surface_hover: str
    surface_active: str
    border: str
    text: str
    text_muted: str
    text_subtle: str
    accent: str
    accent_hover: str
    accent_soft: str
    accent_text: str
    danger: str
    warning: str
    success: str
    code_bg: str
    code_text: str
    shadow: str


LIGHT = Theme(
    name="light",
    window="#f4f5f7",
    surface="#ffffff",
    surface_alt="#eef0f3",
    surface_hover="#e9eefc",
    surface_active="#dce6ff",
    border="#e0e4ea",
    text="#273343",
    text_muted="#515760",
    text_subtle="#656c75",
    accent="#456b9e",
    accent_hover="#244f9f",
    accent_soft="#dce6ff",
    accent_text="#ffffff",
    danger="#b42318",
    warning="#9a6700",
    success="#0f766e",
    code_bg="#1f2430",
    code_text="#d7dae0",
    shadow="rgba(20, 24, 31, 0.10)",
)

DARK = Theme(
    name="dark",
    window="#191e26",
    surface="#202731",
    surface_alt="#272f3b",
    surface_hover="#2e3a4c",
    surface_active="#34486a",
    border="#343e4d",
    text="#e1e7ef",
    text_muted="#c1c8d2",
    text_subtle="#8f98a6",
    accent="#8fb4ff",
    accent_hover="#adc8ff",
    accent_soft="#26395d",
    accent_text="#101620",
    danger="#ff9b93",
    warning="#f4c75f",
    success="#76d7c4",
    code_bg="#11161d",
    code_text="#d9dee7",
    shadow="rgba(0, 0, 0, 0.35)",
)


def get_theme(name: ThemeName) -> Theme:
    if name == "dark":
        return DARK
    return LIGHT


def theme_palette(theme: Theme) -> QPalette:
    """Build an opaque palette that follows the app theme, not the OS scheme."""
    palette = QPalette()
    surface = QColor(theme.surface)
    window = QColor(theme.window)
    text = QColor(theme.text)
    muted = QColor(theme.text_muted)
    subtle = QColor(theme.text_subtle)
    hover = QColor(theme.surface_hover)
    border = QColor(theme.border)
    accent = QColor(theme.accent)
    groups = (
        QPalette.ColorGroup.Active,
        QPalette.ColorGroup.Inactive,
        QPalette.ColorGroup.Disabled,
    )
    for group in groups:
        for role, color in (
            (QPalette.ColorRole.Window, window),
            (QPalette.ColorRole.WindowText, text),
            (QPalette.ColorRole.Base, surface),
            (QPalette.ColorRole.AlternateBase, QColor(theme.surface_alt)),
            (QPalette.ColorRole.Text, text),
            (QPalette.ColorRole.Button, surface),
            (QPalette.ColorRole.ButtonText, text),
            (QPalette.ColorRole.Highlight, hover),
            (QPalette.ColorRole.HighlightedText, text),
            (QPalette.ColorRole.ToolTipBase, QColor(theme.surface_alt)),
            (QPalette.ColorRole.ToolTipText, text),
            (QPalette.ColorRole.PlaceholderText, muted),
            (QPalette.ColorRole.Light, surface),
            (QPalette.ColorRole.Mid, border),
            (QPalette.ColorRole.Dark, border),
            (QPalette.ColorRole.Shadow, window),
            (QPalette.ColorRole.Link, accent),
            (QPalette.ColorRole.BrightText, QColor(theme.accent_text)),
        ):
            palette.setColor(group, role, color)
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
        QPalette.ColorRole.HighlightedText,
    ):
        palette.setColor(QPalette.ColorGroup.Disabled, role, subtle)
    return palette


def apply_theme_palette(target, theme: Theme) -> None:
    """Apply the app theme palette to QApplication or a single widget."""
    if target is None or not hasattr(target, "setPalette"):
        return
    target.setPalette(theme_palette(theme))


_ACTIVE_MENU_THEME = LIGHT
_MENU_THEME_FILTER = None


class _MenuThemeFilter(QObject):
    """Re-theme every QMenu popup so Windows dark mode cannot leak through."""

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Show and isinstance(watched, QMenu):
            apply_menu_theme(watched, _ACTIVE_MENU_THEME)
        return False


def install_menu_theme_filter(app, theme: Theme) -> None:
    """Keep showing menus aligned with the current in-app theme."""
    global _ACTIVE_MENU_THEME, _MENU_THEME_FILTER
    _ACTIVE_MENU_THEME = theme
    if app is None:
        return
    if _MENU_THEME_FILTER is None:
        _MENU_THEME_FILTER = _MenuThemeFilter(app)
        app.installEventFilter(_MENU_THEME_FILTER)


def apply_app_theme(app, theme: Theme) -> None:
    """Make native popups follow the in-app Light/Dark theme."""
    apply_theme_palette(app, theme)
    install_menu_theme_filter(app, theme)


def apply_menu_theme(menu, theme: Theme) -> None:
    """Give a popup menu an opaque themed surface, palette, and stylesheet."""
    if menu is None or not hasattr(menu, "setPalette"):
        return
    palette = theme_palette(theme)
    surface = QColor(theme.surface)
    text = QColor(theme.text)
    hover = QColor(theme.surface_hover)
    subtle = QColor(theme.text_subtle)
    for group in (
        QPalette.ColorGroup.Active,
        QPalette.ColorGroup.Inactive,
        QPalette.ColorGroup.Disabled,
    ):
        palette.setColor(group, QPalette.ColorRole.Window, surface)
        palette.setColor(group, QPalette.ColorRole.Base, surface)
        palette.setColor(group, QPalette.ColorRole.Button, surface)
        palette.setColor(group, QPalette.ColorRole.WindowText, text)
        palette.setColor(group, QPalette.ColorRole.Text, text)
        palette.setColor(group, QPalette.ColorRole.ButtonText, text)
        palette.setColor(group, QPalette.ColorRole.Highlight, hover)
        palette.setColor(group, QPalette.ColorRole.HighlightedText, text)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, subtle)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, subtle)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, subtle)
    widgets = [menu]
    finder = getattr(menu, "findChildren", None)
    if callable(finder):
        widgets.extend(finder(QMenu))
    for widget in widgets:
        widget.setPalette(palette)
        fill = getattr(widget, "setAutoFillBackground", None)
        if callable(fill):
            fill(True)
        if getattr(widget, "objectName", lambda: "")() == "documentTabsMenu":
            continue
        sheet = getattr(widget, "setStyleSheet", None)
        if callable(sheet):
            sheet(menu_stylesheet(theme))


def apply_combo_popup_theme(combo, theme: Theme) -> None:
    """Give the popup its own opaque surface, outside toolbar transparency."""
    view = combo.view()
    palette = QPalette(view.palette())
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive,
                  QPalette.ColorGroup.Disabled):
        for role, color in (
            (QPalette.ColorRole.Base, theme.surface),
            (QPalette.ColorRole.Window, theme.surface),
            (QPalette.ColorRole.Text, theme.text),
            (QPalette.ColorRole.WindowText, theme.text),
            (QPalette.ColorRole.Highlight, theme.accent_soft),
            (QPalette.ColorRole.HighlightedText, theme.text),
        ):
            palette.setColor(group, role, QColor(color))
    for widget in (view, view.viewport(), view.window()):
        widget.setPalette(palette)
        widget.setAutoFillBackground(True)
    # A parent's toolbar QWidget rule also matches the private popup and its
    # viewport. Local styles take precedence over that transparent background.
    view.window().setStyleSheet(f"background-color: {theme.surface}; color: {theme.text};")
    view.setStyleSheet(f"""
QAbstractItemView {{
    background-color: {theme.surface}; color: {theme.text};
    border: 1px solid {theme.border}; outline: none;
    selection-background-color: {theme.accent_soft};
    selection-color: {theme.text};
}}
QAbstractItemView::item {{ min-height: 32px; padding: 2px 12px; }}
QAbstractItemView::item:selected {{ background-color: {theme.accent_soft}; color: {theme.text}; }}
""")
    view.viewport().setStyleSheet(f"background-color: {theme.surface};")


ICONS: dict[str, str] = {
    "library": (
        '<path d="M4 19.5V4.8A1.8 1.8 0 0 1 5.8 3H20v16H5.8A1.8 1.8 0 0 0 4 20.8"/>'
        '<path d="M4 19.5A1.5 1.5 0 0 0 5.5 21H20"/>'
        '<path d="M8 7h8"/>'
    ),
    "folder": (
        '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.7-.9l-.8-1.2A2 2 0 0 0 7.9 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>'
    ),
    "folder-open": (
        '<path d="M6 17h12.4a2 2 0 0 0 1.9-1.4l2.1-6.4A1.5 1.5 0 0 0 21 7H10l-2-2H4a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h1.2a2 2 0 0 0 .8-2Z"/>'
        '<path d="M2 9h20"/>'
    ),
    "folder-plus": (
        '<path d="M6 17h12.4a2 2 0 0 0 1.9-1.4l2.1-6.4A1.5 1.5 0 0 0 21 7H10l-2-2H4a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h1.2a2 2 0 0 0 .8-2Z"/>'
        '<path d="M2 9h20"/>'
        '<path d="M12 11v6"/>'
        '<path d="M9 14h6"/>'
    ),
    "search": '<path d="m21 21-4.3-4.3"/><circle cx="11" cy="11" r="8"/>',
    "sun": (
        '<circle cx="12" cy="12" r="4"/>'
        '<path d="M12 2v2"/>'
        '<path d="M12 20v2"/>'
        '<path d="m4.9 4.9 1.4 1.4"/>'
        '<path d="m17.7 17.7 1.4 1.4"/>'
        '<path d="M2 12h2"/>'
        '<path d="M20 12h2"/>'
        '<path d="m6.3 17.7-1.4 1.4"/>'
        '<path d="m19.1 4.9-1.4 1.4"/>'
    ),
    "moon": '<path d="M12 3a6.6 6.6 0 0 0 8.8 8.8A9 9 0 1 1 12 3Z"/>',
    "refresh": (
        '<path d="M21 12a9 9 0 0 1-15.3 6.4L3 16"/>'
        '<path d="M3 16h5v5"/>'
        '<path d="M3 12A9 9 0 0 1 18.3 5.6L21 8"/>'
        '<path d="M21 8h-5V3"/>'
    ),
    "panel-left": (
        '<rect x="3" y="4" width="18" height="16" rx="2"/>'
        '<path d="M9 4v16"/>'
    ),
    "panel-right": (
        '<rect x="3" y="4" width="18" height="16" rx="2"/>'
        '<path d="M15 4v16"/>'
    ),
    "x": '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    "chevron-left": '<path d="m15 18-6-6 6-6"/>',
    "chevron-right": '<path d="m9 18 6-6-6-6"/>',
    "file-text": (
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/>'
        '<path d="M14 2v6h6"/>'
        '<path d="M16 13H8"/>'
        '<path d="M16 17H8"/>'
        '<path d="M10 9H8"/>'
    ),
    "history": (
        '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/>'
        '<path d="M3 3v5h5"/>'
        '<path d="M12 7v5l3 2"/>'
    ),
    "list-tree": (
        '<path d="M21 12h-8"/>'
        '<path d="M21 6H8"/>'
        '<path d="M21 18h-8"/>'
        '<path d="M3 6h1"/>'
        '<path d="M3 12h1"/>'
        '<path d="M3 18h1"/>'
        '<path d="M8 12h1"/>'
        '<path d="M8 18h1"/>'
    ),
    "alert": (
        '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z"/>'
        '<path d="M12 9v4"/>'
        '<path d="M12 17h.01"/>'
    ),
    "circle-arrow-up": (
        '<circle cx="12" cy="12" r="10"/>'
        '<path d="m16 12-4-4-4 4"/>'
        '<path d="M12 16V8"/>'
    ),
    "pencil": (
        '<path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/>'
        '<path d="m15 5 4 4"/>'
    ),
    "eye": (
        '<path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/>'
        '<circle cx="12" cy="12" r="3"/>'
    ),
    "file-down": (
        '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/>'
        '<path d="M14 2v4a2 2 0 0 0 2 2h4"/>'
        '<path d="M12 18v-6"/>'
        '<path d="m9 15 3 3 3-3"/>'
    ),
    "highlighter": (
        '<path d="m9 11-6 6v3h9l3-3"/>'
        '<path d="m22 12-4.6 4.6a2 2 0 0 1-2.8 0l-5.2-5.2a2 2 0 0 1 0-2.8L14 4"/>'
    ),
    "copy": (
        '<rect x="9" y="9" width="13" height="13" rx="2"/>'
        '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
    ),
    "image": (
        '<rect x="3" y="3" width="18" height="18" rx="2"/>'
        '<circle cx="9" cy="9" r="2"/>'
        '<path d="m21 15-3.1-3.1a2 2 0 0 0-2.8 0L6 21"/>'
    ),
    "workflow": (
        '<rect x="3" y="3" width="6" height="6" rx="1"/>'
        '<rect x="15" y="15" width="6" height="6" rx="1"/>'
        '<path d="M9 6h3a3 3 0 0 1 3 3v6"/>'
        '<path d="M6 9v8a2 2 0 0 0 2 2h7"/>'
    ),
    "columns": (
        '<rect x="3" y="4" width="18" height="16" rx="2"/>'
        '<path d="M12 4v16"/>'
    ),
    "layers": (
        '<path d="m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z"/>'
        '<path d="m22 12.33-8.57 3.9a2 2 0 0 1-1.66 0L2 12.33"/>'
        '<path d="m22 17.33-8.57 3.9a2 2 0 0 1-1.66 0L2 17.33"/>'
    ),
    "play": '<polygon points="6 4 20 12 6 20 6 4"/>',
    "pause": (
        '<rect x="6" y="4" width="4" height="16"/>'
        '<rect x="14" y="4" width="4" height="16"/>'
    ),
    "square": '<rect x="5" y="5" width="14" height="14" rx="2"/>',
    "gauge": (
        '<path d="m12 14 4-4"/>'
        '<path d="M3.34 19a10 10 0 1 1 17.32 0"/>'
    ),
}


def svg_icon(name: str, color: str, size: int = 20) -> QIcon:
    path = ICONS.get(name)
    if path is None:
        raise KeyError(f"Unknown icon: {name}")

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{path}</svg>"""
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()

    return QIcon(pixmap)


def menu_stylesheet(theme: Theme) -> str:
    return f"""
QMenu {{
    background: {theme.surface};
    border: 1px solid {theme.border};
    border-radius: 4px;
    color: {theme.text};
}}
QMenu::item {{
    padding: 6px 20px 6px 28px;
    color: {theme.text};
    background: transparent;
}}
QMenu::item:selected {{
    background: {theme.surface_hover};
    color: {theme.text};
}}
QMenu::item:disabled {{
    color: {theme.text_subtle};
    background: transparent;
}}
QMenu::item:selected:disabled {{
    background: {theme.surface_alt};
    color: {theme.text_subtle};
}}
QMenu::separator {{
    height: 1px;
    background: {theme.border};
    margin: 4px 8px;
}}
QMenu::indicator {{
    width: 14px;
    height: 14px;
    margin-left: 6px;
}}
QMenu::indicator:non-exclusive:unchecked,
QMenu::indicator:exclusive:unchecked {{
    background: {theme.surface};
    border: 1px solid {theme.border};
    border-radius: 2px;
}}
QMenu::indicator:non-exclusive:checked,
QMenu::indicator:exclusive:checked {{
    background: {theme.accent};
    border: 1px solid {theme.accent};
    border-radius: 2px;
}}
QMenu::indicator:disabled {{
    background: {theme.surface_alt};
    border: 1px solid {theme.border};
}}
QMenu::right-arrow {{
    width: 10px;
    height: 10px;
    margin-right: 6px;
}}
"""


def app_stylesheet(theme: Theme) -> str:
    combo_arrow = _combo_arrow_url(theme)
    spin_up_arrow = (_ASSETS_DIR / f"chevron-up-{theme.name}.svg").as_posix()
    return f"""
QMainWindow {{
    background: {theme.window};
    color: {theme.text};
    font-family: {UI_FONT_FAMILY};
    font-size: {UI_FONT_SIZE}px;
}}
QWidget {{
    color: {theme.text};
    font-family: {UI_FONT_FAMILY};
    font-size: {UI_FONT_SIZE}px;
}}
QWidget:disabled {{
    color: {theme.text_subtle};
}}
QSplitter::handle {{
    background: {theme.border};
}}
QSplitter::handle:hover {{
    background: {theme.surface_hover};
}}
QToolTip {{
    background: {theme.surface_alt};
    border: 1px solid {theme.border};
    color: {theme.text};
    padding: 6px 8px;
}}
QMenuBar {{
    background: {theme.surface};
    color: {theme.text};
    border-bottom: 1px solid {theme.border};
}}
QMenuBar::item {{
    background: transparent;
    color: {theme.text};
    padding: 4px 10px;
}}
QMenuBar::item:selected {{
    background: {theme.surface_hover};
    color: {theme.text};
}}
QMenuBar::item:pressed {{
    background: {theme.surface_active};
    color: {theme.text};
}}
{menu_stylesheet(theme)}
QDialog {{
    background: {theme.window};
    color: {theme.text};
}}
QMessageBox {{
    background: {theme.window};
}}
QMessageBox QLabel, QInputDialog QLabel, QDialog QLabel {{
    background: transparent;
    color: {theme.text};
}}
QDialog QTabWidget::pane {{
    background: {theme.surface};
    border: 1px solid {theme.border};
    border-radius: 6px;
    top: -1px;
}}
QDialog QScrollArea#preferencesScroll,
QDialog QWidget#preferencesViewport,
QDialog QWidget#preferencesPage {{
    background: {theme.surface};
    color: {theme.text};
}}
QDialog QTabBar {{
    background: transparent;
    border: none;
}}
QDialog QTabBar::tab {{
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    color: {theme.text_muted};
    min-height: 32px;
    padding: 0 14px;
}}
QDialog QTabBar::tab:hover {{
    background: {theme.surface_hover};
    color: {theme.text};
}}
QDialog QTabBar::tab:selected {{
    background: {theme.accent_soft};
    border-bottom: 2px solid {theme.accent};
    color: {theme.text};
}}
QDialog QGroupBox {{
    border: 1px solid {theme.border};
    border-radius: 6px;
    color: {theme.text};
    margin-top: 16px;
    padding-top: 10px;
}}
QDialog QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    top: 2px;
    padding: 0 4px;
    color: {theme.text_muted};
}}
QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {theme.surface};
    border: 1px solid {theme.border};
    border-radius: {CONTROL_RADIUS}px;
    color: {theme.text};
    min-height: 32px;
    padding: 2px 10px;
}}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
    border-color: {theme.accent};
}}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: {FOCUS_BORDER}px solid {theme.accent};
}}
QSpinBox:disabled, QDoubleSpinBox:disabled {{
    background: {theme.surface_alt};
    color: {theme.text_subtle};
}}
QSpinBox, QDoubleSpinBox {{
    padding-right: 26px;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 22px;
    border: none;
    border-left: 1px solid {theme.border};
    border-top-right-radius: {CONTROL_RADIUS}px;
    background: transparent;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 22px;
    border: none;
    border-left: 1px solid {theme.border};
    border-bottom-right-radius: {CONTROL_RADIUS}px;
    background: transparent;
}}
QSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover {{
    background: {theme.surface_hover};
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url('{spin_up_arrow}');
    width: 10px;
    height: 10px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url('{combo_arrow}');
    width: 10px;
    height: 10px;
}}
QComboBox::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox::down-arrow {{
    image: url('{combo_arrow}');
    width: 12px;
    height: 12px;
    margin-right: 6px;
}}
QComboBox QAbstractItemView {{
    background: {theme.surface};
    border: 1px solid {theme.border};
    color: {theme.text};
    selection-background-color: {theme.surface_hover};
    selection-color: {theme.text};
    outline: none;
}}
QCheckBox {{
    background: transparent;
    color: {theme.text};
}}
QLineEdit, QTextEdit, QPlainTextEdit {{
    background: {theme.surface};
    border: 1px solid {theme.border};
    border-radius: 6px;
    color: {theme.text};
    min-height: 32px;
    padding: 6px 10px;
    selection-background-color: {theme.accent_soft};
    selection-color: {theme.text};
}}
QLineEdit:hover, QTextEdit:hover, QPlainTextEdit:hover {{
    border-color: {theme.accent};
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border: {FOCUS_BORDER}px solid {theme.accent};
    background: {theme.surface};
}}
QLineEdit:disabled, QTextEdit:disabled, QPlainTextEdit:disabled {{
    background: {theme.surface_alt};
    border-color: {theme.border};
    color: {theme.text_subtle};
}}
QPushButton {{
    background: {theme.surface};
    border: 1px solid {theme.border};
    border-radius: 6px;
    color: {theme.text};
    min-height: {HIT_TARGET}px;
    min-width: {HIT_TARGET}px;
    padding: 0 12px;
}}
QPushButton:hover {{
    background: {theme.surface_hover};
    border-color: {theme.accent};
    color: {theme.text};
}}
QPushButton:focus {{
    border: {FOCUS_BORDER}px solid {theme.accent};
}}
QPushButton:pressed, QPushButton:checked {{
    background: {theme.surface_active};
    border-color: {theme.accent};
}}
QPushButton:disabled {{
    background: {theme.surface_alt};
    border-color: {theme.border};
    color: {theme.text_subtle};
}}
QScrollBar:vertical {{
    background: {theme.surface_alt};
    width: 12px;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background: {theme.border};
    border-radius: 6px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: {theme.text_subtle};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar:horizontal {{
    background: {theme.surface_alt};
    height: 12px;
    margin: 0;
}}
QScrollBar::handle:horizontal {{
    background: {theme.border};
    border-radius: 6px;
    min-width: 28px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {theme.text_subtle};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0;
}}
"""


def toolbar_stylesheet(theme: Theme) -> str:
    return f"""
QWidget#toolbar, QFrame#toolbar, QWidget#topToolbar, QFrame#topToolbar {{
    background: {theme.surface};
    border-bottom: 1px solid {theme.border};
    min-height: {TOOLBAR_HEIGHT}px;
    max-height: {TOOLBAR_HEIGHT}px;
}}
QWidget#topToolbar QWidget:!QMenu, QFrame#topToolbar QWidget:!QMenu {{
    background: transparent;
}}
QToolButton,
QWidget#toolbar QPushButton, QFrame#toolbar QPushButton,
QWidget#topToolbar QPushButton, QFrame#topToolbar QPushButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    color: {theme.text_muted};
    min-height: {HIT_TARGET}px;
    min-width: {HIT_TARGET}px;
    padding: 0;
}}
QToolButton:hover,
QWidget#toolbar QPushButton:hover, QFrame#toolbar QPushButton:hover,
QWidget#topToolbar QPushButton:hover, QFrame#topToolbar QPushButton:hover {{
    background: {theme.surface_hover};
    border-color: {theme.surface_hover};
    color: {theme.text};
}}
QToolButton:focus,
QWidget#toolbar QPushButton:focus, QFrame#toolbar QPushButton:focus,
QWidget#topToolbar QPushButton:focus, QFrame#topToolbar QPushButton:focus {{
    border: {FOCUS_BORDER}px solid {theme.accent};
}}
QToolButton:pressed, QToolButton:checked,
QWidget#toolbar QPushButton:pressed, QWidget#toolbar QPushButton:checked,
QFrame#toolbar QPushButton:pressed, QFrame#toolbar QPushButton:checked,
QWidget#topToolbar QPushButton:pressed, QWidget#topToolbar QPushButton:checked,
QFrame#topToolbar QPushButton:pressed, QFrame#topToolbar QPushButton:checked {{
    background: {theme.surface_active};
    border-color: {theme.accent};
    color: {theme.text};
}}
QToolButton:disabled,
QWidget#toolbar QPushButton:disabled, QFrame#toolbar QPushButton:disabled,
QWidget#topToolbar QPushButton:disabled, QFrame#topToolbar QPushButton:disabled {{
    background: transparent;
    border-color: transparent;
    color: {theme.text_subtle};
}}
{menu_stylesheet(theme)}
QWidget#topToolbar QMenu, QFrame#topToolbar QMenu {{
    background: {theme.surface};
    border: 1px solid {theme.border};
    color: {theme.text};
}}
"""


def panel_stylesheet(theme: Theme) -> str:
    return f"""
QTabBar QToolButton {{
    background: {theme.surface};
    color: {theme.text_muted};
    border: 1px solid {theme.border};
}}
QTabBar QToolButton:hover {{ background: {theme.surface_hover}; }}
QWidget#panel, QFrame#panel, QWidget#leftPanel, QFrame#leftPanel {{
    background: {theme.surface};
    border-right: 1px solid {theme.border};
    color: {theme.text};
    min-width: {PANEL_WIDTH}px;
}}
QWidget#panelHeader, QFrame#panelHeader {{
    background: {theme.surface};
    border-bottom: 1px solid {theme.border};
    min-height: {TOOLBAR_HEIGHT}px;
}}
QWidget#panelHeader QWidget:!QMenu, QFrame#panelHeader QWidget:!QMenu {{
    background: transparent;
}}
QLabel {{
    background: transparent;
    color: {theme.text};
}}
QLabel[muted="true"] {{
    color: {theme.text_muted};
}}
{menu_stylesheet(theme)}
QLabel#panelTitle {{
    color: {theme.text};
    font-size: 13px;
    font-weight: 600;
}}
QPushButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    color: {theme.text_muted};
    min-height: {HIT_TARGET}px;
    min-width: {HIT_TARGET}px;
    padding: 0 8px;
}}
QPushButton:hover {{
    background: {theme.surface_hover};
    border-color: {theme.surface_hover};
    color: {theme.text};
}}
QPushButton:focus {{
    border-color: {theme.accent};
}}
QPushButton:pressed, QPushButton:checked {{
    background: {theme.surface_active};
    border-color: {theme.accent};
    color: {theme.text};
}}
QPushButton:disabled {{
    background: transparent;
    border-color: transparent;
    color: {theme.text_subtle};
}}
QTabWidget {{
    background: {theme.surface};
    border: none;
}}
QTabWidget::pane {{
    border: none;
    background: {theme.surface};
}}
QTabBar {{
    background: {theme.surface};
    border: none;
}}
QTabBar::tab {{
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    color: {theme.text_muted};
    min-height: 36px;
    padding: 0 12px;
}}
QTabBar::tab:hover {{
    background: {theme.surface_hover};
    color: {theme.text};
}}
QTabBar::tab:selected {{
    background: {theme.accent_soft};
    border-bottom: 2px solid {theme.accent};
    color: {theme.text};
}}
QTabBar::tab:!selected {{
    background: transparent;
}}
QTabBar::tab:disabled {{
    background: transparent;
    border-bottom-color: transparent;
    color: {theme.text_subtle};
}}
"""


def collection_stylesheet(theme: Theme, widget_name: str) -> str:
    return f"""
{widget_name} {{
    background: {theme.surface};
    border: none;
    color: {theme.text};
    outline: 0;
    show-decoration-selected: 1;
}}
{widget_name}:focus {{
    border: {FOCUS_BORDER}px solid {theme.accent};
}}
{widget_name}:disabled {{
    background: {theme.surface_alt};
    color: {theme.text_subtle};
}}
{widget_name}::item {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    color: {theme.text};
    min-height: 32px;
    padding: 6px 8px;
}}
{widget_name}::item:hover {{
    background: {theme.surface_hover};
    color: {theme.text};
}}
{widget_name}::item:selected {{
    background: {theme.surface_active};
    border-color: {theme.accent_soft};
    color: {theme.text};
}}
{widget_name}::item:selected:active {{
    background: {theme.surface_active};
    border-color: {theme.accent};
    color: {theme.text};
}}
{widget_name}::item:disabled {{
    background: transparent;
    color: {theme.text_subtle};
}}
{widget_name}::branch {{
    background: transparent;
}}
{widget_name}::branch:hover {{
    background: {theme.surface_hover};
}}
"""
