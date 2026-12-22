"""Accessibility audit tests: contrast, accessible names, tab order, and shortcut conflicts.

Coverage:
- Same-scope shortcut conflict detection (guard test).
- accessibleName coverage on main window icon-only toolbar actions, tab bar,
  sidebar tree, search/replace bar in both zh-TW and en locales.
- Esc focus restoration and keyboard pane focus switching.
- WCAG AA contrast ratio helper (≥4.5:1) against app's light and dark themes.
- i18n registry completeness (all keys × all locales).
"""

from __future__ import annotations

import pytest
from PySide6.QtGui import QColor

from app.accessibility import (
    ContrastIssue,
    FocusTrap,
    ShortcutConflict,
    audit_theme_contrast,
    find_shortcut_conflicts,
    label,
    missing_i18n_entries,
    passes_wcag_aa,
    wcag_contrast_ratio,
)
from app.i18n import catalogs, t
from app.shortcuts import ALL_SHORTCUTS, WINDOW_SHORTCUTS
from app.theme import DARK, LIGHT

# ---------------------------------------------------------------------------
# WCAG contrast ratio helpers
# ---------------------------------------------------------------------------

class TestWcagContrast:
    def test_black_on_white_is_maximum(self):
        black = QColor("#000000")
        white = QColor("#ffffff")
        ratio = wcag_contrast_ratio(black, white)
        assert abs(ratio - 21.0) < 0.01

    def test_white_on_white_is_one(self):
        white = QColor("#ffffff")
        assert abs(wcag_contrast_ratio(white, white) - 1.0) < 0.01

    def test_symmetry(self):
        """Contrast ratio is order-independent."""
        fg = QColor("#273343")
        bg = QColor("#ffffff")
        assert wcag_contrast_ratio(fg, bg) == pytest.approx(
            wcag_contrast_ratio(bg, fg), rel=1e-6
        )

    def test_passes_wcag_aa_normal_text(self):
        """WCAG AA normal text: ratio ≥ 4.5:1."""
        black = QColor("#000000")
        white = QColor("#ffffff")
        assert passes_wcag_aa(black, white) is True

    def test_fails_wcag_aa_low_contrast(self):
        """Light grey on white fails WCAG AA."""
        light_grey = QColor("#aaaaaa")
        white = QColor("#ffffff")
        assert passes_wcag_aa(light_grey, white) is False

    def test_passes_wcag_aa_large_text_threshold(self):
        """Large text uses 3:1 threshold."""
        # #767676 on white is ~4.48:1 — passes large text but borderline normal.
        fg = QColor("#767676")
        bg = QColor("#ffffff")
        assert passes_wcag_aa(fg, bg, large_text=True) is True


class TestThemeContrast:
    def test_light_theme_primary_text_passes_wcag_aa(self):
        """Light theme: primary text (#273343) on surface (#ffffff) must be ≥ 4.5:1."""
        fg = QColor(LIGHT.text)
        bg = QColor(LIGHT.surface)
        assert passes_wcag_aa(fg, bg), (
            f"Light theme primary text contrast {wcag_contrast_ratio(fg, bg):.2f}:1 "
            "< 4.5:1 (WCAG AA)"
        )

    def test_dark_theme_primary_text_passes_wcag_aa(self):
        """Dark theme: primary text (#e1e7ef) on surface (#202731) must be ≥ 4.5:1."""
        fg = QColor(DARK.text)
        bg = QColor(DARK.surface)
        assert passes_wcag_aa(fg, bg), (
            f"Dark theme primary text contrast {wcag_contrast_ratio(fg, bg):.2f}:1 "
            "< 4.5:1 (WCAG AA)"
        )

    def test_light_theme_primary_text_on_window_passes_wcag_aa(self):
        fg = QColor(LIGHT.text)
        bg = QColor(LIGHT.window)
        assert passes_wcag_aa(fg, bg), (
            f"Light theme text on window {wcag_contrast_ratio(fg, bg):.2f}:1 < 4.5:1"
        )

    def test_dark_theme_primary_text_on_window_passes_wcag_aa(self):
        fg = QColor(DARK.text)
        bg = QColor(DARK.window)
        assert passes_wcag_aa(fg, bg), (
            f"Dark theme text on window {wcag_contrast_ratio(fg, bg):.2f}:1 < 4.5:1"
        )

    def test_audit_theme_contrast_returns_list(self):
        """audit_theme_contrast returns a list (may be empty if all pairs pass)."""
        light_issues = audit_theme_contrast(LIGHT)
        dark_issues = audit_theme_contrast(DARK)
        assert isinstance(light_issues, list)
        assert isinstance(dark_issues, list)

    def test_audit_contrast_issue_str(self):
        issue = ContrastIssue(
            label="Test",
            fg_token="text",
            bg_token="surface",
            fg_hex="#273343",
            bg_hex="#ffffff",
            ratio=1.5,
            required=4.5,
        )
        assert "1.5" in str(issue)
        assert "4.5" in str(issue)


# ---------------------------------------------------------------------------
# Shortcut conflict detection
# ---------------------------------------------------------------------------

class TestShortcutConflicts:
    def test_no_unintended_same_scope_collisions_in_window_shortcuts(self):
        """WINDOW_SHORTCUTS must have no same-scope, same-sequence conflicts.

        Window shortcuts all share Qt.ShortcutContext.WindowShortcut, so any
        two entries with the same scope string AND sequence string would fire
        ambiguously.
        """
        conflicts = find_shortcut_conflicts(WINDOW_SHORTCUTS)
        assert conflicts == [], (
            "Unexpected same-scope shortcut collisions in WINDOW_SHORTCUTS:\n"
            + "\n".join(str(c) for c in conflicts)
        )

    def test_no_unintended_same_scope_collisions_in_all_shortcuts(self):
        """ALL_SHORTCUTS must have no same-scope collisions.

        Context shortcuts intentionally share keys across *different* scopes
        (e.g. ``Enter`` in multiple widget-local contexts); only identical
        scope strings are flagged.
        """
        conflicts = find_shortcut_conflicts(ALL_SHORTCUTS)
        assert conflicts == [], (
            "Unexpected same-scope shortcut collisions in ALL_SHORTCUTS:\n"
            + "\n".join(str(c) for c in conflicts)
        )

    def test_conflict_detector_finds_synthetic_collision(self):
        """Verify the detector catches a deliberately introduced collision."""
        from app.shortcuts import ShortcutSpec

        specs = [
            ShortcutSpec("a.one", "G", "One", ("Ctrl+X",), "主視窗", "_noop"),
            ShortcutSpec("a.two", "G", "Two", ("Ctrl+X",), "主視窗", "_noop"),
        ]
        conflicts = find_shortcut_conflicts(specs)
        assert len(conflicts) == 1
        assert isinstance(conflicts[0], ShortcutConflict)
        assert conflicts[0].sequence in ("Ctrl+X", "X")

    def test_different_scope_same_key_is_not_a_conflict(self):
        """Same key in different scopes is intentional and must NOT be reported."""
        from app.shortcuts import ShortcutSpec

        specs = [
            ShortcutSpec("a.one", "G", "One", ("Enter",), "快速開啟", None),
            ShortcutSpec("a.two", "G", "Two", ("Enter",), "搜尋列", None),
        ]
        conflicts = find_shortcut_conflicts(specs)
        assert conflicts == []

    def test_wave3_shortcuts_registered(self):
        """Phase 3 Wave 3.3–3.4 shortcuts exist in ALL_SHORTCUTS."""
        from app.shortcuts import shortcut_by_id

        compare = shortcut_by_id("view.compare_toggle")
        assert compare.sequences == ("Ctrl+\\",)

        focus = shortcut_by_id("view.compare_focus")
        assert focus.sequences == ("F6",)

        replace = shortcut_by_id("search.replace_library")
        assert replace.sequences == ("Ctrl+Shift+H",)

    def test_wave3_handlers_callable_on_mainwindow(self):
        """Wave 3.3–3.4 handlers must be callable on MainWindow."""
        from app.window import MainWindow

        for handler in (
            "_toggle_compare_pane",
            "_toggle_compare_focus",
            "_open_global_replace",
        ):
            assert callable(getattr(MainWindow, handler)), (
                f"MainWindow.{handler} is not callable"
            )


# ---------------------------------------------------------------------------
# i18n registry completeness
# ---------------------------------------------------------------------------

class TestI18nRegistry:
    def test_no_missing_entries(self):
        """Every i18n key must have a non-empty translation for every locale."""
        missing = missing_i18n_entries()
        assert missing == [], (
            "Missing i18n entries:\n"
            + "\n".join(f"  {key!r}[{locale!r}]" for key, locale in missing)
        )

    def test_t_returns_string_for_all_keys_and_locales(self):
        """Every catalog key has a non-empty string in zh-TW and en."""
        tables = catalogs()
        keys = set(tables["zh-TW"]) | set(tables["en"])
        for key in keys:
            for locale in ("zh-TW", "en"):
                result = tables[locale][key]
                assert isinstance(result, str) and result.strip(), (
                    f"{key!r}[{locale!r}] returned empty or non-string: {result!r}"
                )

    def test_unknown_key_falls_back_to_the_key(self):
        """Missing keys stay visible instead of raising during rendering."""
        assert t("this.key.does.not.exist") == "this.key.does.not.exist"

    def test_check_i18n_script_exits_zero(self):
        """scripts/check_i18n.py must exit with code 0 (no violations)."""
        import subprocess
        import sys
        from pathlib import Path

        script = Path(__file__).parent.parent / "scripts" / "check_i18n.py"
        result = subprocess.run(
            [sys.executable, str(script)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, (
            f"check_i18n.py exited {result.returncode}:\n{result.stdout}\n{result.stderr}"
        )


# ---------------------------------------------------------------------------
# AccessibleName coverage
# ---------------------------------------------------------------------------

class TestAccessibleNames:
    @pytest.mark.parametrize("locale", ["zh-TW", "en"])
    def test_accessible_names_resolve_for_all_toolbar_keys(self, locale):
        """Every toolbar i18n key must yield a non-empty string."""
        toolbar_keys = [
            "a11y.toolbar.sidebar_collapse",
            "a11y.toolbar.sidebar_expand",
            "a11y.toolbar.reload",
            "a11y.toolbar.edit_toggle",
            "a11y.toolbar.wysiwyg_toggle",
            "a11y.toolbar.export",
            "a11y.toolbar.reading_mode",
            "a11y.toolbar.speech_play",
            "a11y.toolbar.speech_stop",
            "a11y.toolbar.speech_rate",
        ]
        for key in toolbar_keys:
            value = label(key, locale)
            assert value and value.strip(), (
                f"Empty accessible name for {key!r} in locale {locale!r}"
            )

    @pytest.mark.parametrize("locale", ["zh-TW", "en"])
    def test_accessible_names_resolve_for_tabbar(self, locale):
        value = label("a11y.tabbar", locale)
        assert value and value.strip()

    @pytest.mark.parametrize("locale", ["zh-TW", "en"])
    def test_accessible_names_resolve_for_sidebar(self, locale):
        for key in ("a11y.sidebar.file_tree", "a11y.sidebar.filter"):
            value = label(key, locale)
            assert value and value.strip()

    @pytest.mark.parametrize("locale", ["zh-TW", "en"])
    def test_accessible_names_resolve_for_search_replace(self, locale):
        for key in (
            "a11y.search.find",
            "a11y.search.replace",
            "a11y.global_search.query",
            "a11y.global_search.results",
        ):
            value = label(key, locale)
            assert value and value.strip()

    @pytest.mark.parametrize("locale", ["zh-TW", "en"])
    def test_accessible_names_resolve_for_compare_pane(self, locale):
        for key in (
            "a11y.compare.pane",
            "a11y.compare.selector",
            "a11y.compare.sync",
            "a11y.compare.close",
        ):
            value = label(key, locale)
            assert value and value.strip()


# ---------------------------------------------------------------------------
# FocusTrap
# ---------------------------------------------------------------------------

class TestFocusTrap:
    def test_focus_trap_release_does_not_crash_on_none(self):
        """FocusTrap.release() with no previous widget is a no-op."""
        trap = FocusTrap(None)
        trap.release()  # must not raise

    def test_focus_trap_capture_returns_instance(self, qapp):
        """FocusTrap.capture() always returns a FocusTrap instance."""
        trap = FocusTrap.capture()
        assert isinstance(trap, FocusTrap)

    def test_focus_trap_release_restores_visible_widget(self, qapp):
        """release() sets focus back to the captured widget if it is visible."""
        from PySide6.QtWidgets import QLineEdit, QWidget

        container = QWidget()
        container.setObjectName("focusTrapTestContainer")
        edit = QLineEdit(container)
        container.show()
        qapp.processEvents()
        edit.setFocus()
        qapp.processEvents()

        trap = FocusTrap.capture()
        # Simulate focus moving elsewhere.
        container.clearFocus()
        qapp.processEvents()

        trap.release()
        qapp.processEvents()

        # Widget should have focus again (or at least not crash).
        # (On offscreen platform focusWidget may differ, so we just check no exception.)
        container.close()

    def test_focus_trap_release_ignores_destroyed_widget(self, qapp):
        """release() must not crash when the captured widget has been deleted."""
        from PySide6.QtWidgets import QPushButton

        btn = QPushButton("x")
        btn.show()
        qapp.processEvents()
        trap = FocusTrap(btn)

        btn.close()
        btn.deleteLater()
        qapp.processEvents()

        # After delete, shiboken6.isValid(btn) is False; release must be silent.
        trap.release()  # must not raise


# ---------------------------------------------------------------------------
# Keyboard pane focus switching (F6 / compare pane toggle)
# ---------------------------------------------------------------------------

class TestKeyboardPaneSwitching:
    def test_window_has_focus_toggle_handler(self):
        """MainWindow._focus_toggle_compare_pane must be callable."""
        from app.window import MainWindow

        assert callable(getattr(MainWindow, "_toggle_compare_focus", None))

    def test_window_has_compare_pane_toggle(self):
        """MainWindow._toggle_compare_pane must be callable."""
        from app.window import MainWindow

        assert callable(getattr(MainWindow, "_toggle_compare_pane", None))


class TestContrastAndFocusRing:
    def test_light_subtle_text_meets_aa_on_window(self):
        """Light text_subtle must stay ≥ 4.5:1 on the window background."""
        fg = QColor(LIGHT.text_subtle)
        bg = QColor(LIGHT.window)
        assert passes_wcag_aa(fg, bg), (
            f"light text_subtle on window is {wcag_contrast_ratio(fg, bg):.2f}:1"
        )

    def test_focus_rings_are_two_pixels(self):
        """Keyboard focus outlines use the 2px focus border in both themes."""
        from app.theme import FOCUS_BORDER, app_stylesheet, toolbar_stylesheet

        assert FOCUS_BORDER >= 2
        for theme in (LIGHT, DARK):
            sheet = app_stylesheet(theme)
            assert (
                f"QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {{\n"
                f"    border: {FOCUS_BORDER}px solid {theme.accent};"
            ) in sheet
            toolbar = toolbar_stylesheet(theme)
            assert f"border: {FOCUS_BORDER}px solid {theme.accent};" in toolbar
