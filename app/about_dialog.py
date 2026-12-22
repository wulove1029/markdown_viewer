"""About dialog with product summary and third-party license viewer."""

from __future__ import annotations

import html
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .i18n import t
from .theme import Theme, app_stylesheet, get_theme
from .version import APP_NAME, RELEASE_NOTES, VERSION

LICENSE_FILENAME = "THIRD_PARTY_LICENSES.txt"

# Built-in summary used when Track P0/P1 has not yet bundled the full notice file.
FALLBACK_LICENSE_SUMMARY = """\
Markdown Viewer third-party components (summary)

This build looks for a bundled THIRD_PARTY_LICENSES.txt. When that file is
not present, the following core components and licenses apply:

- PySide6 / Qt for Python — GNU Lesser General Public License v3.0 (LGPL-3.0)
- pypdfium2 — Apache-2.0 / BSD-style PDFium notices (see upstream project)
- pypdf — BSD-3-Clause
- Vditor — MIT
- Mermaid — MIT
- KaTeX — MIT
- markdown-it-py — MIT
- mdit-py-plugins — MIT
- Pygments — BSD-2-Clause
- pypdfium2 / pypdf / QtPdf — PDF rendering and document structure
- python-docx — MIT
- python-pptx — MIT
- Pillow — HPND
- PyYAML — MIT
- Send2Trash — BSD-3-Clause
- psutil — BSD-3-Clause

Full license texts ship with a packaged release when THIRD_PARTY_LICENSES.txt
is included next to the application or inside the frozen bundle.
"""


def bundled_search_roots() -> list[Path]:
    """Return candidate roots for frozen bundles and the source checkout."""
    roots: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass))
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent)
    roots.append(Path(__file__).resolve().parent.parent)
    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root)
        if key in seen:
            continue
        seen.add(key)
        unique.append(root)
    return unique


def find_bundled_file(*relative_parts: str) -> Path | None:
    """Return the first existing bundled file under known resource roots."""
    for root in bundled_search_roots():
        candidate = root.joinpath(*relative_parts)
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def load_third_party_licenses() -> tuple[str, bool]:
    """Load bundled license text, or a clean built-in summary.

    Returns ``(text, from_file)``. Missing or unreadable notice files fall
    back without raising, so About stays usable before Track P0/P1 lands.
    """
    path = find_bundled_file(LICENSE_FILENAME)
    if path is None:
        return FALLBACK_LICENSE_SUMMARY.strip() + "\n", False
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return FALLBACK_LICENSE_SUMMARY.strip() + "\n", False
    if not text.strip():
        return FALLBACK_LICENSE_SUMMARY.strip() + "\n", False
    return text, True


def about_stylesheet(theme: Theme) -> str:
    """Dialog stylesheet aligned with the app light/dark theme tokens."""
    return (
        app_stylesheet(theme)
        + f"""
QDialog#aboutDialog {{
    background: {theme.window};
    color: {theme.text};
}}
QLabel#aboutTitle {{
    color: {theme.text};
    font-size: 22px;
    font-weight: 700;
}}
QLabel#aboutPositioning, QLabel#aboutVersion, QLabel#aboutNotes {{
    color: {theme.text_muted};
}}
QPlainTextEdit#aboutLicenses {{
    background: {theme.surface};
    color: {theme.text};
    border: 1px solid {theme.border};
    border-radius: 6px;
    padding: 8px;
}}
QTabWidget#aboutTabs::pane {{
    background: {theme.surface};
    border: 1px solid {theme.border};
    border-radius: 6px;
}}
"""
    )


class AboutDialog(QDialog):
    """Native About window with a scrollable third-party license viewer."""

    def __init__(self, parent=None, *, theme: Theme | str | None = None):
        super().__init__(parent)
        if isinstance(theme, Theme):
            self._theme = theme
        elif isinstance(theme, str):
            self._theme = get_theme("dark" if theme == "dark" else "light")
        else:
            parent_theme = getattr(parent, "_theme", None)
            self._theme = parent_theme if isinstance(parent_theme, Theme) else get_theme("light")

        self.setObjectName("aboutDialog")
        self.setWindowTitle(t("about.title"))
        self.setModal(True)
        self.resize(640, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        self._tabs = QTabWidget()
        self._tabs.setObjectName("aboutTabs")
        self._tabs.addTab(self._build_about_page(), t("about.tab.about"))
        self._tabs.addTab(self._build_licenses_page(), t("about.tab.licenses"))
        root.addWidget(self._tabs, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close_btn = buttons.button(QDialogButtonBox.StandardButton.Close)
        if close_btn is not None:
            close_btn.setText(t("about.close"))
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        root.addWidget(buttons)

        self.apply_theme(self._theme)

    def _build_about_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)

        title = QLabel(APP_NAME)
        title.setObjectName("aboutTitle")
        layout.addWidget(title)

        version = QLabel(t("about.version", version=VERSION))
        version.setObjectName("aboutVersion")
        layout.addWidget(version)

        positioning = QLabel(t("about.positioning"))
        positioning.setObjectName("aboutPositioning")
        positioning.setWordWrap(True)
        layout.addWidget(positioning)

        notes_heading = QLabel(t("about.release_notes"))
        notes_heading.setObjectName("aboutNotes")
        layout.addWidget(notes_heading)

        notes = QLabel("".join(f"• {html.escape(item)}<br>" for item in RELEASE_NOTES))
        notes.setObjectName("aboutNotes")
        notes.setWordWrap(True)
        notes.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(notes)
        layout.addStretch(1)
        return page

    def _build_licenses_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        heading = QLabel(t("about.licenses.heading"))
        heading.setWordWrap(True)
        layout.addWidget(heading)

        text, from_file = load_third_party_licenses()
        self._licenses_from_file = from_file
        if not from_file:
            note = QLabel(t("about.licenses.fallback_note"))
            note.setObjectName("aboutLicenseFallback")
            note.setWordWrap(True)
            layout.addWidget(note)

        viewer = QPlainTextEdit()
        viewer.setObjectName("aboutLicenses")
        viewer.setReadOnly(True)
        viewer.setPlainText(text)
        layout.addWidget(viewer, 1)
        self._license_view = viewer
        return page

    def apply_theme(self, theme: Theme) -> None:
        self._theme = theme
        self.setStyleSheet(about_stylesheet(theme))

    @property
    def license_text(self) -> str:
        return self._license_view.toPlainText()

    @property
    def licenses_loaded_from_file(self) -> bool:
        return bool(self._licenses_from_file)


def show_about_dialog(parent=None) -> AboutDialog:
    """Create, theme, and exec the About dialog."""
    from .accessibility import exec_with_focus_restore

    theme = getattr(parent, "_theme", None)
    dialog = AboutDialog(parent, theme=theme if isinstance(theme, Theme) else None)
    exec_with_focus_restore(dialog)
    return dialog
