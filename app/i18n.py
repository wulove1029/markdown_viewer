"""Minimal UI-string localisation helper.

The app targets Traditional Chinese (zh-TW) as its primary locale, with an
English (en) fallback for every string.  Strings are registered as a flat
dict keyed by an ASCII dotted ID; the active locale is controlled by the
``ui_language`` QSettings key (values: ``"zh-TW"`` or ``"en"``).

Usage::

    from app.i18n import t
    button.setAccessibleName(t("toolbar.sidebar_collapse"))

Adding a new string: extend ``_STRINGS`` with both ``"zh-TW"`` and ``"en"``
translations.  ``scripts/check_i18n.py`` enforces that every key carries both
locales with non-empty strings.
"""

from __future__ import annotations

from PySide6.QtCore import QSettings

_ORG = "MarkdownViewer"
_APP = "MarkdownViewer"

# Registry: { key: { locale: translated_string } }
_STRINGS: dict[str, dict[str, str]] = {
    # ── Toolbar ────────────────────────────────────────────────────────────
    "toolbar.sidebar_collapse": {
        "zh-TW": "收合側邊欄",
        "en": "Collapse sidebar",
    },
    "toolbar.sidebar_expand": {
        "zh-TW": "展開側邊欄",
        "en": "Expand sidebar",
    },
    "toolbar.theme_light": {
        "zh-TW": "切換至淺色主題",
        "en": "Switch to light theme",
    },
    "toolbar.theme_dark": {
        "zh-TW": "切換至深色主題",
        "en": "Switch to dark theme",
    },
    "toolbar.settings": {
        "zh-TW": "設定",
        "en": "Settings",
    },
    "toolbar.shortcuts": {
        "zh-TW": "鍵盤快捷鍵",
        "en": "Keyboard shortcuts",
    },
    "toolbar.reload": {
        "zh-TW": "重新載入文件",
        "en": "Reload document",
    },
    "toolbar.edit_toggle": {
        "zh-TW": "切換編輯模式",
        "en": "Toggle edit mode",
    },
    "toolbar.wysiwyg_toggle": {
        "zh-TW": "切換 Office 視覺編輯",
        "en": "Toggle Office WYSIWYG editing",
    },
    "toolbar.export": {
        "zh-TW": "匯出文件",
        "en": "Export document",
    },
    "toolbar.reading_mode": {
        "zh-TW": "文件閱讀與編輯模式",
        "en": "Document reading and editing mode",
    },
    # ── Tab bar ────────────────────────────────────────────────────────────
    "tabbar.label": {
        "zh-TW": "文件分頁列",
        "en": "Document tab bar",
    },
    # ── Sidebar / file tree ────────────────────────────────────────────────
    "sidebar.file_tree": {
        "zh-TW": "側邊欄檔案瀏覽器",
        "en": "Sidebar file browser",
    },
    "sidebar.search_filter": {
        "zh-TW": "篩選檔案",
        "en": "Filter files",
    },
    # ── Search / replace bar ───────────────────────────────────────────────
    "search.find_input": {
        "zh-TW": "搜尋文字",
        "en": "Search text",
    },
    "search.replace_input": {
        "zh-TW": "取代文字",
        "en": "Replace text",
    },
    "search.prev_button": {
        "zh-TW": "上一個結果",
        "en": "Previous result",
    },
    "search.next_button": {
        "zh-TW": "下一個結果",
        "en": "Next result",
    },
    "search.close_button": {
        "zh-TW": "關閉搜尋列",
        "en": "Close search bar",
    },
    "search.case_button": {
        "zh-TW": "區分大小寫",
        "en": "Match case",
    },
    "search.regex_button": {
        "zh-TW": "使用正規表達式",
        "en": "Use regular expression",
    },
    "search.replace_one_button": {
        "zh-TW": "取代此筆",
        "en": "Replace this match",
    },
    "search.replace_all_button": {
        "zh-TW": "全部取代",
        "en": "Replace all",
    },
    # ── Global search / replace ────────────────────────────────────────────
    "global_search.query_input": {
        "zh-TW": "搜尋文件庫",
        "en": "Search library",
    },
    "global_search.replace_input": {
        "zh-TW": "取代文字（跨文件）",
        "en": "Replace text (cross-file)",
    },
    "global_search.results_list": {
        "zh-TW": "搜尋結果列表",
        "en": "Search results list",
    },
    # ── Compare pane ───────────────────────────────────────────────────────
    "compare.pane": {
        "zh-TW": "比較窗格",
        "en": "Compare pane",
    },
    "compare.toggle": {
        "zh-TW": "開啟／關閉比較窗格",
        "en": "Toggle compare pane",
    },
    "compare.file_picker": {
        "zh-TW": "選取比較文件",
        "en": "Select file to compare",
    },
    "compare.splitter": {
        "zh-TW": "調整比較窗格寬度",
        "en": "Resize compare pane",
    },
    # ── Command palette ────────────────────────────────────────────────────
    "palette.input": {
        "zh-TW": "命令搜尋輸入",
        "en": "Command palette input",
    },
    "palette.results": {
        "zh-TW": "命令搜尋結果",
        "en": "Command palette results",
    },
    # ── Quick open ─────────────────────────────────────────────────────────
    "quick_open.input": {
        "zh-TW": "快速開啟文件輸入",
        "en": "Quick open input",
    },
    "quick_open.results": {
        "zh-TW": "快速開啟結果",
        "en": "Quick open results",
    },
    # ── Settings dialog ────────────────────────────────────────────────────
    "settings.dialog": {
        "zh-TW": "設定對話框",
        "en": "Settings dialog",
    },
    # ── Shortcuts dialog ───────────────────────────────────────────────────
    "shortcuts.dialog": {
        "zh-TW": "鍵盤快捷鍵對話框",
        "en": "Keyboard shortcuts dialog",
    },
    "shortcuts.search_input": {
        "zh-TW": "快捷鍵搜尋",
        "en": "Search shortcuts",
    },
}


def _active_locale() -> str:
    """Return the active UI locale (``"zh-TW"`` or ``"en"``)."""
    settings = QSettings(_ORG, _APP)
    lang = str(settings.value("ui_language", "zh-TW") or "zh-TW")
    return lang if lang in ("zh-TW", "en") else "zh-TW"


def t(key: str, locale: str | None = None) -> str:
    """Return the localised string for *key*.

    *locale* defaults to the active application locale.  Pass ``"zh-TW"`` or
    ``"en"`` to override.  Raises ``KeyError`` for an unknown key so that
    ``check_i18n.py`` can detect missing entries.
    """
    entry = _STRINGS[key]
    resolved = locale or _active_locale()
    # Fall back to zh-TW if the requested locale is absent (should not happen
    # for a well-maintained registry, but keeps the UI safe).
    return entry.get(resolved) or entry["zh-TW"]


def all_keys() -> tuple[str, ...]:
    """Return all registered i18n keys (used by check_i18n.py)."""
    return tuple(_STRINGS)


SUPPORTED_LOCALES: tuple[str, ...] = ("zh-TW", "en")
