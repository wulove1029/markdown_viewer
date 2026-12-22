"""Custom UI internationalization for Markdown Viewer.

Qt ``.ts`` / ``.qm`` catalogs and the lupdate/lrelease toolchain are not used.
Supported languages are Traditional Chinese (``zh-TW``, default fallback) and
English (``en``).  The persisted setting ``ui_language`` accepts ``system``
(the default), ``zh-TW``, or ``en``.  When the user has not saved a language
yet, ``system`` follows the Qt/OS locale: Traditional Chinese locales
(``zh_TW``, ``zh_HK``, ``zh_MO``, ``zh-Hant*``) resolve to ``zh-TW``; every
other locale, including ``zh_CN``, resolves to ``en``.
"""

from __future__ import annotations

import locale
import os
import re
from collections.abc import Mapping

SUPPORTED_LANGUAGES: tuple[str, ...] = ("zh-TW", "en")
DEFAULT_LANGUAGE = "zh-TW"
SYSTEM_SETTING = "system"
UI_LANGUAGE_KEY = "ui_language"
UI_LANGUAGE_DEFAULT = SYSTEM_SETTING
UI_LANGUAGE_CHOICES: tuple[str, ...] = (SYSTEM_SETTING, "zh-TW", "en")

_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

# Catalogs are the single source of truth for Wave 3.0 UI strings.  zh-TW
# values match the existing Traditional Chinese labels so default rendering
# stays byte-for-byte identical for current tests.
_ZH_TW: dict[str, str] = {
    "settings.title": "偏好設定",
    "settings.tab.appearance": "外觀",
    "settings.tab.reading": "閱讀",
    "settings.tab.export": "匯出",
    "settings.tab.behavior": "行為",
    "settings.tab.translate": "翻譯",
    "settings.tab.about": "關於",
    "settings.ok": "確定",
    "settings.cancel": "取消",
    "settings.theme": "主題",
    "settings.theme.light": "淺色",
    "settings.theme.dark": "深色",
    "settings.zoom": "內容縮放",
    "settings.appearance.hint": "閱讀字級、行寬與紙張色彩可在「閱讀」頁調整。",
    "settings.language": "介面語言",
    "settings.language.system": "系統預設",
    "settings.language.zh_tw": "繁體中文",
    "settings.language.en": "English",
    "settings.language.restart": "變更介面語言後，請重新啟動應用程式以套用。",
    "settings.about.version": "版本　{version}",
    "menu.file": "檔案(&F)",
    "menu.edit": "編輯(&E)",
    "menu.format": "格式(&O)",
    "menu.view": "檢視(&V)",
    "menu.tools": "工具(&T)",
    "menu.settings": "設定(&S)",
    "menu.help": "說明(&H)",
    "menu.file.export_pdf": "匯出 PDF…",
    "menu.file.export_ppt": "匯出 PPT…",
    "menu.file.export_word": "匯出 Word…",
    "menu.file.export_html": "匯出 HTML…",
    "menu.file.export_html_portable": "匯出為可攜式 HTML（單檔）…",
    "menu.export.powerpoint": "匯出 PowerPoint…",
    "menu.help.export_diagnostics": "匯出效能診斷…",
    "menu.settings.preferences": "偏好設定…",
    "web.language": "zh-TW",
    "web.editor.loading": "正在載入編輯器…",
    "web.hello": "你好，{name}",
    "replace.toggle": "取代",
    "replace.placeholder": "取代為",
    "replace.case": "區分大小寫",
    "replace.whole_word": "全字比對",
    "replace.regex": "正則運算式",
    "replace.scope.library": "文件庫",
    "replace.scope.folder": "目前資料夾",
    "replace.scope.tabs": "開啟的分頁",
    "replace.preview": "預覽",
    "replace.execute": "全部取代",
    "replace.cancel": "取消",
    "replace.restore": "還原上次取代",
    "replace.confirm.title": "確認跨文件取代",
    "replace.confirm.body": "將修改 {files} 個檔案、{matches} 處",
    "replace.confirm.backup": "備份資料夾：{path}",
    "replace.confirm.memory": "開啟中的編輯器只改記憶體，可用 Ctrl+Z 還原。",
    "replace.progress": "正在取代… {done}/{total}",
    "replace.summary.title": "取代結果",
    "replace.summary.body": (
        "已修改 {files} 個檔案、{matches} 處。"
        "略過 {skipped} 項，錯誤 {errors} 項。"
    ),
    "replace.summary.backup": "備份資料夾：{path}",
    "replace.summary.cancelled": "已取消，其餘檔案未修改。",
    "replace.empty_query": "請輸入要尋找的文字",
    "replace.pattern_too_long": "搜尋文字過長",
    "replace.no_matches": "找不到可取代的內容",
    "replace.no_library": "尚未加入文件庫，請到「檔案」加入資料夾",
    "replace.no_folder": "尚未選擇資料夾",
    "replace.no_backup": "沒有可還原的取代紀錄",
    "replace.restored": "已還原 {count} 個檔案",
    "replace.error.regex": "正則運算式無效：{detail}",
    "replace.error.replacement": "取代字串無法套用：{detail}",
    "replace.skip.read_only": "唯讀檔案",
    "replace.skip.symlink": "符號連結或重新解析點",
    "replace.skip.unc": "UNC 路徑",
    "replace.skip.binary": "無法辨識文字編碼或二進位檔",
    "replace.skip.wysiwyg": "Office 編輯器尚未同步 Markdown",
    "replace.skip.external": "檔案在預覽後已被外部修改",
    "replace.skip.drift": "預覽後內容已變更",
    "replace.skip.missing": "檔案不存在或無法存取",
    "replace.skip.encoding": "取代結果無法用原編碼 {encoding} 寫回",
    "replace.skip.document_undo": "開啟中的編輯器請在該分頁按 Ctrl+Z 復原",
    "replace.skip.document_changed": "編輯器已有後續修改，請手動復原",
    "replace.restore_invalid": "備份紀錄無法讀取",

    "a11y.toolbar.sidebar_collapse": "收合側邊欄",
    "a11y.toolbar.sidebar_expand": "展開側邊欄",
    "a11y.toolbar.reload": "重新載入文件",
    "a11y.toolbar.edit_toggle": "切換編輯模式",
    "a11y.toolbar.wysiwyg_toggle": "切換 Office 視覺編輯",
    "a11y.toolbar.export": "匯出文件",
    "a11y.toolbar.reading_mode": "文件閱讀與編輯模式",
    "a11y.toolbar.speech_play": "朗讀或暫停",
    "a11y.toolbar.speech_stop": "停止朗讀",
    "a11y.toolbar.speech_rate": "切換語速",
    "speech.play": "朗讀",
    "speech.pause": "暫停朗讀",
    "speech.resume": "繼續朗讀",
    "speech.stop": "停止朗讀",
    "speech.rate": "語速：{name}",
    "speech.rate.slow": "慢",
    "speech.rate.normal": "正常",
    "speech.rate.fast": "快",
    "speech.rate.tip": "語速：{name}（再按切換）",
    "speech.menu.toggle": "朗讀／暫停",
    "speech.menu.stop": "停止朗讀",
    "speech.menu.rate": "切換語速",
    "speech.empty": "這份文件沒有可朗讀的內容",
    "speech.unavailable": "這台電腦沒有可用的語音引擎，無法朗讀",
    "speech.not_markdown": "請先開啟 Markdown 文件再朗讀",
    "speech.office": "Office 編輯模式不支援朗讀，請先回到閱讀模式",
    "speech.finished": "朗讀完成",
    "a11y.tabbar": "文件分頁列",
    "a11y.sidebar.file_tree": "側邊欄檔案瀏覽器",
    "a11y.sidebar.filter": "篩選檔案",
    "a11y.search.find": "搜尋文字",
    "a11y.search.replace": "取代文字",
    "a11y.global_search.query": "搜尋文件庫",
    "a11y.global_search.results": "搜尋結果列表",
    "a11y.compare.pane": "比較窗格",
    "a11y.compare.selector": "選取比較文件",
    "a11y.compare.sync": "同步捲動",
    "a11y.compare.portal": "自動參照",
    "a11y.compare.bind": "綁定參照",
    "a11y.compare.close": "關閉比較窗格",
    "a11y.palette.input": "命令搜尋輸入",
    "a11y.palette.results": "命令搜尋結果",
    "a11y.settings.dialog": "設定對話框",
    "a11y.shortcuts.dialog": "鍵盤快捷鍵對話框",
    "a11y.shortcuts.search": "快捷鍵搜尋",
    "settings.reading.letter_spacing": "字距",
    "settings.reading.letter_spacing.reset": "重設字距",
    "settings.reading.paper.eye_care": "護眼綠",
    "settings.reading.paper.soft_gray": "柔和灰",
    "settings.reading.paper.low_contrast_dark": "低對比暗黑",
    "settings.reading.link_hover": "連結預覽",
    "settings.reading.link_hover.ctrl": "Ctrl + 懸停",
    "settings.reading.link_hover.hover": "直接懸停",
    "settings.reading.link_hover.off": "關閉",
    "menu.help.shortcuts": "鍵盤快捷鍵…",
    "menu.help.check_updates": "檢查更新…",
    "menu.help.manage_license": "管理 Pro 授權…",
    "menu.help.about": "關於 Markdown Viewer",
    "about.title": "關於 Markdown Viewer",
    "about.tab.about": "關於",
    "about.tab.licenses": "開放原始碼授權",
    "about.version": "版本 {version}",
    "about.positioning": (
        "本機優先的 Markdown 與研究工作台。"
        "筆記留在你的電腦上，閱讀、整理與寫作都不必先連上雲端。"
    ),
    "about.release_notes": "本版更新",
    "about.licenses.heading": "第三方開放原始碼授權",
    "about.licenses.fallback_note": "尚未找到完整授權檔，以下為內建元件摘要。",
    "about.close": "關閉",
    "license.title": "管理 Pro 授權",
    "license.heading": "Pro 授權",
    "license.tier": "方案",
    "license.device": "裝置",
    "license.expires": "到期",
    "license.key": "授權金鑰",
    "license.key.placeholder": "貼上授權金鑰",
    "license.activate": "啟用",
    "license.reverify": "重新驗證",
    "license.deactivate": "解除此裝置授權",
    "license.preview": "目前為全功能預覽模式",
    "license.preview.detail": "授權服務尚未接入。此版本可完整使用，稍後可在此啟用 Pro。",
    "license.preview.action": "目前為全功能預覽模式，尚無法變更授權。",
    "license.status.unknown": "授權狀態不明",
    "license.status.active": "已啟用",
    "license.status.unlicensed": "尚未啟用",
    "license.status.inactive": "未啟用",
    "license.status.invalid": "授權無效",
    "license.status.expired": "授權已到期",
    "license.status.error": "授權檢查失敗",
    "license.tier.pro": "Pro",
    "license.tier.free": "免費",
    "license.offline_grace": "目前離線，沿用本機已驗證的授權",
    "license.empty_key": "請輸入授權金鑰",
    "license.error.generic": "無法完成授權操作，請稍後再試。",
    "license.error.invalid": "授權金鑰無效或無法啟用。",
    "license.success.generic": "授權狀態已更新。",
    "license.close": "關閉",
}

_EN: dict[str, str] = {
    "settings.title": "Preferences",
    "settings.tab.appearance": "Appearance",
    "settings.tab.reading": "Reading",
    "settings.tab.export": "Export",
    "settings.tab.behavior": "Behavior",
    "settings.tab.translate": "Translate",
    "settings.tab.about": "About",
    "settings.ok": "OK",
    "settings.cancel": "Cancel",
    "settings.theme": "Theme",
    "settings.theme.light": "Light",
    "settings.theme.dark": "Dark",
    "settings.zoom": "Content zoom",
    "settings.appearance.hint": "Font size, line width, and paper color are on the Reading page.",
    "settings.language": "Interface language",
    "settings.language.system": "System default",
    "settings.language.zh_tw": "Traditional Chinese",
    "settings.language.en": "English",
    "settings.language.restart": "Restart the application to apply the interface language.",
    "settings.about.version": "Version {version}",
    "menu.file": "File(&F)",
    "menu.edit": "Edit(&E)",
    "menu.format": "Format(&O)",
    "menu.view": "View(&V)",
    "menu.tools": "Tools(&T)",
    "menu.settings": "Settings(&S)",
    "menu.help": "Help(&H)",
    "menu.file.export_pdf": "Export PDF…",
    "menu.file.export_ppt": "Export PPT…",
    "menu.file.export_word": "Export Word…",
    "menu.file.export_html": "Export HTML…",
    "menu.file.export_html_portable": "Export portable HTML (single file)…",
    "menu.export.powerpoint": "Export PowerPoint…",
    "menu.help.export_diagnostics": "Export performance diagnostics…",
    "menu.settings.preferences": "Preferences…",
    "web.language": "en",
    "web.editor.loading": "Loading editor…",
    "web.hello": "Hello, {name}",
    "replace.toggle": "Replace",
    "replace.placeholder": "Replace with",
    "replace.case": "Match case",
    "replace.whole_word": "Whole word",
    "replace.regex": "Regular expression",
    "replace.scope.library": "Library",
    "replace.scope.folder": "Current folder",
    "replace.scope.tabs": "Open tabs",
    "replace.preview": "Preview",
    "replace.execute": "Replace all",
    "replace.cancel": "Cancel",
    "replace.restore": "Undo last replace",
    "replace.confirm.title": "Confirm cross-file replace",
    "replace.confirm.body": "This will update {files} files and {matches} matches",
    "replace.confirm.backup": "Backup folder: {path}",
    "replace.confirm.memory": "Open editors are changed in memory only. Press Ctrl+Z to undo.",
    "replace.progress": "Replacing… {done}/{total}",
    "replace.summary.title": "Replace results",
    "replace.summary.body": (
        "Updated {files} files and {matches} matches. "
        "Skipped {skipped}; {errors} failed."
    ),
    "replace.summary.backup": "Backup folder: {path}",
    "replace.summary.cancelled": "Cancelled; remaining files were left unchanged.",
    "replace.empty_query": "Enter the text to find",
    "replace.pattern_too_long": "Search text is too long",
    "replace.no_matches": "Nothing to replace",
    "replace.no_library": "No library folder yet. Add a folder from File.",
    "replace.no_folder": "No folder is selected",
    "replace.no_backup": "There is no replace backup to restore",
    "replace.restored": "Restored {count} files",
    "replace.error.regex": "Invalid regular expression: {detail}",
    "replace.error.replacement": "The replacement text cannot be applied: {detail}",
    "replace.skip.read_only": "Read-only file",
    "replace.skip.symlink": "Symbolic link or reparse point",
    "replace.skip.unc": "UNC path",
    "replace.skip.binary": "Unrecognized encoding or binary file",
    "replace.skip.wysiwyg": "The Office editor has not synced Markdown yet",
    "replace.skip.external": "The file changed on disk after the preview",
    "replace.skip.drift": "The content changed after the preview",
    "replace.skip.missing": "The file is missing or inaccessible",
    "replace.skip.encoding": "The replacement cannot be saved in the original {encoding} encoding",
    "replace.skip.document_undo": "Undo this change in the open editor with Ctrl+Z",
    "replace.skip.document_changed": "The editor changed afterwards; undo it manually",
    "replace.restore_invalid": "The backup record could not be read",

    "a11y.toolbar.sidebar_collapse": "Collapse sidebar",
    "a11y.toolbar.sidebar_expand": "Expand sidebar",
    "a11y.toolbar.reload": "Reload document",
    "a11y.toolbar.edit_toggle": "Toggle edit mode",
    "a11y.toolbar.wysiwyg_toggle": "Toggle Office WYSIWYG editing",
    "a11y.toolbar.export": "Export document",
    "a11y.toolbar.reading_mode": "Document reading and editing mode",
    "a11y.toolbar.speech_play": "Read aloud or pause",
    "a11y.toolbar.speech_stop": "Stop reading",
    "a11y.toolbar.speech_rate": "Change speech rate",
    "speech.play": "Read aloud",
    "speech.pause": "Pause reading",
    "speech.resume": "Resume reading",
    "speech.stop": "Stop reading",
    "speech.rate": "Speech rate: {name}",
    "speech.rate.slow": "Slow",
    "speech.rate.normal": "Normal",
    "speech.rate.fast": "Fast",
    "speech.rate.tip": "Speech rate: {name} (click to change)",
    "speech.menu.toggle": "Read aloud / Pause",
    "speech.menu.stop": "Stop reading",
    "speech.menu.rate": "Change speech rate",
    "speech.empty": "This document has nothing to read aloud",
    "speech.unavailable": "No speech engine is available on this computer",
    "speech.not_markdown": "Open a Markdown document before reading aloud",
    "speech.office": "Reading aloud is unavailable in Office editing. Return to reading mode.",
    "speech.finished": "Finished reading",
    "a11y.tabbar": "Document tab bar",
    "a11y.sidebar.file_tree": "Sidebar file browser",
    "a11y.sidebar.filter": "Filter files",
    "a11y.search.find": "Search text",
    "a11y.search.replace": "Replace text",
    "a11y.global_search.query": "Search library",
    "a11y.global_search.results": "Search results list",
    "a11y.compare.pane": "Compare pane",
    "a11y.compare.selector": "Select file to compare",
    "a11y.compare.sync": "Synchronize scrolling",
    "a11y.compare.portal": "Auto-follow references",
    "a11y.compare.bind": "Bind reference",
    "a11y.compare.close": "Close compare pane",
    "a11y.palette.input": "Command palette input",
    "a11y.palette.results": "Command palette results",
    "a11y.settings.dialog": "Settings dialog",
    "a11y.shortcuts.dialog": "Keyboard shortcuts dialog",
    "a11y.shortcuts.search": "Search shortcuts",
    "settings.reading.letter_spacing": "Letter spacing",
    "settings.reading.letter_spacing.reset": "Reset letter spacing",
    "settings.reading.paper.eye_care": "Eye-care green",
    "settings.reading.paper.soft_gray": "Soft gray",
    "settings.reading.paper.low_contrast_dark": "Low-contrast dark",
    "settings.reading.link_hover": "Link preview",
    "settings.reading.link_hover.ctrl": "Ctrl + hover",
    "settings.reading.link_hover.hover": "On hover",
    "settings.reading.link_hover.off": "Off",
    "menu.help.shortcuts": "Keyboard shortcuts…",
    "menu.help.check_updates": "Check for updates…",
    "menu.help.manage_license": "Manage Pro License…",
    "menu.help.about": "About Markdown Viewer",
    "about.title": "About Markdown Viewer",
    "about.tab.about": "About",
    "about.tab.licenses": "Open-source licenses",
    "about.version": "Version {version}",
    "about.positioning": (
        "A local-first Markdown and research workbench. "
        "Your notes stay on this computer, so you can read, organize, "
        "and write without a cloud account."
    ),
    "about.release_notes": "What's new",
    "about.licenses.heading": "Third-party open-source licenses",
    "about.licenses.fallback_note": (
        "The full license file is not bundled yet. This is a built-in summary of core components."
    ),
    "about.close": "Close",
    "license.title": "Manage Pro License",
    "license.heading": "Pro license",
    "license.tier": "Plan",
    "license.device": "Device",
    "license.expires": "Expires",
    "license.key": "License key",
    "license.key.placeholder": "Paste your license key",
    "license.activate": "Activate",
    "license.reverify": "Re-verify",
    "license.deactivate": "Deactivate this device",
    "license.preview": "Full-feature preview mode",
    "license.preview.detail": (
        "Licensing is not connected yet. This build stays fully usable, "
        "and Pro activation will plug in here later."
    ),
    "license.preview.action": "Full-feature preview mode cannot change a license yet.",
    "license.status.unknown": "License status unavailable",
    "license.status.active": "Active",
    "license.status.unlicensed": "Not activated",
    "license.status.inactive": "Inactive",
    "license.status.invalid": "Invalid license",
    "license.status.expired": "License expired",
    "license.status.error": "License check failed",
    "license.tier.pro": "Pro",
    "license.tier.free": "Free",
    "license.offline_grace": "Offline; using the last verified local license",
    "license.empty_key": "Enter a license key",
    "license.error.generic": "The license action could not be completed. Try again.",
    "license.error.invalid": "That license key is invalid or could not be activated.",
    "license.success.generic": "License status updated.",
    "license.close": "Close",
}

_CATALOGS: dict[str, dict[str, str]] = {
    "zh-TW": _ZH_TW,
    "en": _EN,
}

_current_language = DEFAULT_LANGUAGE
_current_setting = UI_LANGUAGE_DEFAULT


def catalogs() -> dict[str, dict[str, str]]:
    """Return a shallow copy of both language catalogs."""
    return {lang: dict(table) for lang, table in _CATALOGS.items()}


def catalog_for(lang: str) -> dict[str, str]:
    """Return the catalog for *lang*, falling back to Traditional Chinese."""
    resolved = lang if lang in _CATALOGS else resolve_language(lang)
    return dict(_CATALOGS.get(resolved, _CATALOGS[DEFAULT_LANGUAGE]))


def placeholder_names(template: str) -> frozenset[str]:
    """Return ``{name}`` placeholder identifiers found in *template*."""
    return frozenset(_PLACEHOLDER.findall(template))


def _normalize_token(value: str) -> str:
    return value.strip().replace("_", "-")


_TRADITIONAL_ZH_REGIONS = frozenset({"tw", "hk", "mo"})


def is_traditional_chinese_locale(locale_name: str) -> bool:
    """Return True for Traditional Chinese OS locales used on first launch."""
    token = _normalize_token(locale_name).lower()
    if not token:
        return False
    token = token.split(".", 1)[0]
    parts = [part for part in token.split("-") if part]
    if not parts or parts[0] != "zh":
        return False
    if "hant" in parts:
        return True
    return len(parts) >= 2 and parts[1] in _TRADITIONAL_ZH_REGIONS


def _language_from_locale_name(locale_name: str) -> str:
    token = _normalize_token(locale_name).lower()
    if not token:
        return DEFAULT_LANGUAGE
    if is_traditional_chinese_locale(token):
        return "zh-TW"
    return "en"


def system_locale_name() -> str:
    """Best-effort Qt / OS locale name such as ``zh_TW`` or ``en_US``."""
    try:
        from PySide6.QtCore import QLocale

        qt_locale = QLocale.system()
        name = str(qt_locale.name() or "").strip()
        if name:
            return name
        bcp47 = str(qt_locale.bcp47Name() or "").strip()
        if bcp47:
            return bcp47
    except Exception:
        pass
    for key in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        raw = os.environ.get(key, "").strip()
        if raw:
            return raw.split(".", 1)[0]
    try:
        current = locale.getlocale()[0]
        if current:
            return current
    except Exception:
        pass
    return DEFAULT_LANGUAGE


def resolve_language(setting_value: str) -> str:
    """Resolve a setting or locale token to ``zh-TW`` or ``en``.

    ``system`` reads the Qt/OS locale: Traditional Chinese locales
    (``zh_TW``, ``zh_HK``, ``zh_MO``, ``zh-Hant*``) become ``zh-TW``;
    every other locale, including ``zh_CN``, becomes ``en``.  Explicit
    aliases such as ``zh_TW``, ``zh-Hant``, and ``en-US`` are accepted.
    Unknown values fall back to ``zh-TW``.
    """
    raw = "" if setting_value is None else str(setting_value).strip()
    if not raw or raw.lower() == SYSTEM_SETTING:
        return _language_from_locale_name(system_locale_name())
    token = _normalize_token(raw)
    lowered = token.lower()
    if lowered in {"zh-tw", "zh-hant", "zh"} or lowered.startswith("zh-"):
        return "zh-TW"
    if lowered == "en" or lowered.startswith("en-"):
        return "en"
    if lowered.startswith("zh"):
        return "zh-TW"
    return DEFAULT_LANGUAGE


def get_language() -> str:
    """Return the active language code (``zh-TW`` or ``en``)."""
    return _current_language


def get_language_setting() -> str:
    """Return the last setting value passed to :func:`set_language`."""
    return _current_setting


def set_language(lang: str) -> str:
    """Activate *lang* (``system``, ``zh-TW``, ``en``, or a locale alias).

    Returns the resolved language code.
    """
    global _current_language, _current_setting
    raw = UI_LANGUAGE_DEFAULT if lang is None else str(lang).strip()
    if not raw:
        raw = UI_LANGUAGE_DEFAULT
    if raw.lower() == SYSTEM_SETTING:
        _current_setting = SYSTEM_SETTING
        _current_language = resolve_language(SYSTEM_SETTING)
        return _current_language
    resolved = resolve_language(raw)
    if raw in UI_LANGUAGE_CHOICES:
        _current_setting = raw
    elif resolved in SUPPORTED_LANGUAGES and (
        _normalize_token(raw).lower().startswith("zh")
        or _normalize_token(raw).lower().startswith("en")
    ):
        _current_setting = resolved
    else:
        _current_setting = resolved
    _current_language = resolved
    return _current_language


def normalize_ui_language_setting(value: object) -> str:
    """Return a persisted ``ui_language`` value: ``system``, ``zh-TW``, or ``en``."""
    raw = "" if value is None else str(value).strip()
    if not raw or raw.lower() == SYSTEM_SETTING:
        return SYSTEM_SETTING
    token = _normalize_token(raw).lower()
    if token in {"zh-tw", "zh-hant", "zh"} or token.startswith("zh"):
        return "zh-TW"
    if token == "en" or token.startswith("en-"):
        return "en"
    return SYSTEM_SETTING


def initialize_from_settings(settings: object | None = None) -> str:
    """Read ``ui_language`` from QSettings (or *settings*) and activate it."""
    stored: object = UI_LANGUAGE_DEFAULT
    try:
        if settings is None:
            from .settings_store import settings as load_settings

            settings = load_settings()
        getter = getattr(settings, "value", None)
        if callable(getter):
            stored = getter(UI_LANGUAGE_KEY, UI_LANGUAGE_DEFAULT)
    except Exception:
        stored = UI_LANGUAGE_DEFAULT
    return set_language(normalize_ui_language_setting(stored))


def t(key: str, **kwargs: object) -> str:
    """Translate *key* in the active language with safe fallback.

    Lookup order is the active catalog, then ``zh-TW``, then *key* itself.
    Formatting errors return the unformatted template so the UI never crashes.
    """
    if not isinstance(key, str) or not key:
        return "" if key is None else str(key)
    active = _CATALOGS.get(_current_language, _CATALOGS[DEFAULT_LANGUAGE])
    template = active.get(key)
    if template is None:
        template = _CATALOGS[DEFAULT_LANGUAGE].get(key, key)
    if not kwargs:
        return template
    try:
        return template.format(**kwargs)
    except (KeyError, ValueError, IndexError):
        return template


def get_vditor_lang(lang: str | None = None) -> str:
    """Map an app language to Vditor's ``zh_TW`` / ``en_US`` codes."""
    if lang is None:
        resolved = _current_language
    else:
        token = _normalize_token(str(lang))
        lowered = token.lower()
        if lowered in {"zh-tw", "zh_tw", "zh-hant"} or str(lang) == "zh_TW":
            return "zh_TW"
        if lowered in {"en", "en-us", "en_us"} or str(lang) == "en_US":
            return "en_US"
        resolved = resolve_language(str(lang))
    return "en_US" if resolved == "en" else "zh_TW"


def get_web_strings(lang: str | None = None) -> dict[str, str]:
    """Return web-facing strings for *lang* (defaults to the active language)."""
    if lang is None:
        resolved = _current_language
    elif lang in _CATALOGS:
        resolved = lang
    else:
        resolved = resolve_language(lang)
    catalog: Mapping[str, str] = _CATALOGS.get(resolved, _CATALOGS[DEFAULT_LANGUAGE])
    return {key: value for key, value in catalog.items() if key.startswith("web.")}
