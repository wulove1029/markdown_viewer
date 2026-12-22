"""Declarative keyboard-shortcut registry used by the window and help UI."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ShortcutSpec:
    """One user-facing keyboard command.

    ``handler`` is set only for shortcuts registered on ``MainWindow``.  The
    contextual entries describe bindings owned by focused widgets or the
    rendered preview, so the help dialog can cover them without creating a
    second, conflicting shortcut.
    """

    command_id: str
    group: str
    label: str
    sequences: tuple[str, ...]
    scope: str
    handler: str | None = None
    owner: str = "window"

    @property
    def is_window_shortcut(self) -> bool:
        return self.handler is not None

    @property
    def menu_hint(self) -> str:
        return self.sequences[0]


# These entries are the single source of truth for MainWindow QShortcuts,
# their menu hints, and their rows in the keyboard-shortcut dialog.
WINDOW_SHORTCUTS: tuple[ShortcutSpec, ...] = (
    ShortcutSpec(
        "view.focus", "檢視與工具", "專注閱讀／寫作", ("Ctrl+Alt+F",),
        "主視窗", "_toggle_focus_workspace",
    ),
    # Alt+Left / Alt+Right are unused elsewhere in this registry. PDF undo
    # keeps Alt+Backspace, which does not overlap these history bindings.
    ShortcutSpec(
        "reading.history_back",
        "檢視與工具",
        "閱讀上一頁",
        ("Alt+Left",),
        "主視窗",
        "_reading_history_back",
    ),
    ShortcutSpec(
        "reading.history_forward",
        "檢視與工具",
        "閱讀下一頁",
        ("Alt+Right",),
        "主視窗",
        "_reading_history_forward",
    ),
    ShortcutSpec(
        "nav.heading_jump",
        "檢視與工具",
        "跳至目前文件標題",
        ("Ctrl+Shift+O",),
        "主視窗",
        "_show_heading_jump",
    ),
    ShortcutSpec(
        "view.reading_focus",
        "檢視與工具",
        "閱讀段落聚焦",
        ("Ctrl+Alt+G",),
        "主視窗",
        "_toggle_reading_focus",
    ),
    ShortcutSpec(
        "view.agents_only", "檢視與工具", "只顯示 AI Agents", ("Ctrl+Alt+A",),
        "主視窗", "_toggle_agents_only",
    ),
    ShortcutSpec(
        "tools.command_palette", "檢視與工具", "命令搜尋", ("Ctrl+Alt+P",),
        "主視窗", "_show_command_palette",
    ),
    ShortcutSpec(
        "file.new",
        "文件",
        "新增筆記（Markdown 或純文字）",
        ("Ctrl+N",),
        "主視窗",
        "_new_note",
    ),
    ShortcutSpec(
        "file.open",
        "文件",
        "開啟文件",
        ("Ctrl+O",),
        "主視窗",
        "_panel_open_file",
    ),
    ShortcutSpec(
        "file.quick_open",
        "文件",
        "快速開啟文件",
        ("Ctrl+P",),
        "主視窗",
        "_quick_open",
    ),
    ShortcutSpec(
        "file.daily_note",
        "文件",
        "開啟今日筆記",
        ("Ctrl+D",),
        "主視窗",
        "_open_daily_note",
    ),
    ShortcutSpec(
        "file.export_pdf",
        "文件",
        "匯出目前 Markdown 為 PDF",
        ("Ctrl+Shift+P",),
        "Markdown 預覽",
        "_export_pdf",
    ),
    ShortcutSpec(
        "tabs.next",
        "分頁",
        "下一個分頁",
        ("Ctrl+Tab",),
        "多分頁",
        "_next_tab",
    ),
    ShortcutSpec(
        "tabs.previous",
        "分頁",
        "上一個分頁",
        ("Ctrl+Shift+Tab",),
        "多分頁",
        "_prev_tab",
    ),
    ShortcutSpec(
        "tabs.close",
        "分頁",
        "關閉目前分頁",
        ("Ctrl+W",),
        "有文件",
        "_close_current_tab",
    ),
    ShortcutSpec(
        "edit.toggle",
        "編輯與搜尋",
        "原始 Markdown 編輯／預覽",
        ("Ctrl+E",),
        "Markdown",
        "_toggle_edit_mode",
    ),
    ShortcutSpec(
        "edit.split",
        "編輯與搜尋",
        "原始 Markdown 並排編輯／預覽",
        ("Ctrl+Shift+E",),
        "Markdown",
        "_toggle_split_mode",
    ),
    ShortcutSpec(
        "edit.save",
        "編輯與搜尋",
        "儲存目前修改",
        ("Ctrl+S",),
        "編輯模式",
        "_save_edits",
    ),
    ShortcutSpec(
        "edit.toggle_wysiwyg",
        "編輯與搜尋",
        "Office 視覺編輯／預覽",
        ("Ctrl+Shift+W",),
        "Markdown",
        "_toggle_office_mode",
    ),
    ShortcutSpec(
        "edit.bold",
        "編輯與搜尋",
        "粗體（切換 **粗體** 標記）",
        ("Ctrl+B",),
        "Markdown 編輯",
        "_format_bold",
        "editor",
    ),
    ShortcutSpec(
        "edit.italic",
        "編輯與搜尋",
        "斜體（切換 *斜體* 標記）",
        ("Ctrl+I",),
        "Markdown 編輯",
        "_format_italic",
        "editor",
    ),
    ShortcutSpec(
        "edit.link",
        "編輯與搜尋",
        "插入 Markdown 連結",
        ("Ctrl+K",),
        "Markdown 編輯",
        "_format_link",
        "editor",
    ),
    ShortcutSpec(
        "edit.ordered_list",
        "編輯與搜尋",
        "切換編號清單",
        ("Ctrl+Shift+7",),
        "Markdown 編輯",
        "_format_ordered_list",
        "editor",
    ),
    ShortcutSpec(
        "edit.bullet_list",
        "編輯與搜尋",
        "切換項目清單",
        ("Ctrl+Shift+8",),
        "Markdown 編輯",
        "_format_bullet_list",
        "editor",
    ),
    ShortcutSpec(
        "search.current",
        "編輯與搜尋",
        "搜尋目前文件；編輯模式為尋找／取代",
        ("Ctrl+F",),
        "有文件",
        "_toggle_search",
    ),
    ShortcutSpec(
        "search.library",
        "編輯與搜尋",
        "搜尋所有文件庫內容",
        ("Ctrl+Shift+F",),
        "文件庫",
        "_open_global_search",
    ),
    ShortcutSpec(
        "search.replace_library",
        "編輯與搜尋",
        "跨文件取代",
        ("Ctrl+Shift+H",),
        "文件庫",
        "_open_global_replace",
    ),
    ShortcutSpec(
        "view.graph",
        "檢視與工具",
        "開啟筆記關聯圖",
        ("Ctrl+G",),
        "文件庫",
        "_open_graph_view",
    ),
    ShortcutSpec(
        "view.zoom_in",
        "檢視與工具",
        "放大內容",
        ("Ctrl++", "Ctrl+="),
        "預覽／Office／PDF",
        "_zoom_in",
    ),
    ShortcutSpec(
        "view.zoom_out",
        "檢視與工具",
        "縮小內容",
        ("Ctrl+-",),
        "預覽／Office／PDF",
        "_zoom_out",
    ),
    ShortcutSpec(
        "view.zoom_reset",
        "檢視與工具",
        "重設內容縮放",
        ("Ctrl+0",),
        "預覽／Office／PDF",
        "_zoom_reset",
    ),
    ShortcutSpec(
        "tools.mermaid_workspace",
        "檢視與工具",
        "開啟 Mermaid 工作區",
        ("Ctrl+Shift+M",),
        "主視窗",
        "_open_mermaid_workspace",
    ),
    ShortcutSpec(
        "view.compare_toggle",
        "檢視與工具",
        "切換右側對照視窗",
        ("Ctrl+\\",),
        "主視窗",
        "_toggle_compare_pane",
    ),
    ShortcutSpec(
        "view.compare_focus",
        "檢視與工具",
        "切換主文件／對照窗格焦點",
        ("F6",),
        "對照視窗開啟時",
        "_toggle_compare_focus",
    ),
    ShortcutSpec(
        "speech.toggle",
        "檢視與工具",
        "朗讀或暫停",
        ("Ctrl+Alt+R",),
        "Markdown 閱讀",
        "_toggle_speech",
    ),
    ShortcutSpec(
        "speech.stop",
        "檢視與工具",
        "停止朗讀",
        ("Ctrl+Alt+S",),
        "朗讀中",
        "_stop_speech",
    ),
    ShortcutSpec(
        "speech.rate",
        "檢視與工具",
        "切換語速",
        ("Ctrl+Alt+Y",),
        "Markdown 閱讀",
        "_cycle_speech_rate",
    ),
    ShortcutSpec(
        "view.bionic_reading",
        "檢視與工具",
        "仿生閱讀",
        ("Ctrl+Alt+B",),
        "主視窗",
        "_toggle_bionic_reading",
    ),
    ShortcutSpec(
        "view.preview_minimap",
        "檢視與工具",
        "預覽縮圖導覽",
        ("Ctrl+Alt+M",),
        "主視窗",
        "_toggle_preview_minimap",
    ),
    ShortcutSpec(
        "view.expand_sections",
        "檢視與工具",
        "展開全部章節",
        ("Ctrl+Alt+E",),
        "主視窗",
        "_expand_preview_sections",
    ),
    ShortcutSpec(
        "view.collapse_sections",
        "檢視與工具",
        "摺疊全部章節",
        ("Ctrl+Alt+Shift+E",),
        "主視窗",
        "_collapse_preview_sections",
    ),
)


# Explicit keyboard handling outside MainWindow's WindowShortcut context.
# Keeping these entries here makes the help window complete while their
# context labels explain why the same key can perform different operations.
CONTEXT_SHORTCUTS: tuple[ShortcutSpec, ...] = (
    ShortcutSpec(
        "search.next",
        "編輯與搜尋",
        "前往下一個搜尋結果",
        ("Enter",),
        "搜尋列",
    ),
    ShortcutSpec(
        "search.previous",
        "編輯與搜尋",
        "返回上一個搜尋結果",
        ("Shift+Enter",),
        "搜尋列",
    ),
    ShortcutSpec(
        "search.close",
        "編輯與搜尋",
        "關閉目前搜尋列",
        ("Esc",),
        "搜尋開啟時",
    ),
    ShortcutSpec(
        "search.library_submit",
        "編輯與搜尋",
        "執行文件庫搜尋",
        ("Enter",),
        "文件庫搜尋",
    ),
    ShortcutSpec(
        "search.replace_one",
        "編輯與搜尋",
        "取代目前找到的一筆",
        ("Enter",),
        "取代欄位",
    ),
    ShortcutSpec(
        "editor.paste_image",
        "編輯與搜尋",
        "貼上圖片，或將網址套用至選取文字",
        ("Ctrl+V",),
        "Markdown 編輯器",
    ),
    ShortcutSpec(
        "editor.slash_commands",
        "編輯與搜尋",
        "開啟快速插入命令",
        ("/",),
        "Markdown 空白行",
    ),
    ShortcutSpec(
        "editor.smart_list_enter",
        "編輯與搜尋",
        "續寫或結束 Markdown 清單",
        ("Enter",),
        "Markdown 清單",
    ),
    ShortcutSpec(
        "quick_open.navigate",
        "快速開啟與連結建議",
        "移動目前選取項目",
        ("↑", "↓"),
        "快速開啟",
    ),
    ShortcutSpec(
        "quick_open.accept",
        "快速開啟與連結建議",
        "開啟選取的文件",
        ("Enter",),
        "快速開啟",
    ),
    ShortcutSpec(
        "quick_open.close",
        "快速開啟與連結建議",
        "關閉快速開啟",
        ("Esc",),
        "快速開啟",
    ),
    ShortcutSpec(
        "wikilink.navigate",
        "快速開啟與連結建議",
        "移動 Wiki 連結建議",
        ("↑", "↓"),
        "Wiki 建議",
    ),
    ShortcutSpec(
        "wikilink.accept",
        "快速開啟與連結建議",
        "套用 Wiki 連結建議",
        ("Enter", "Tab", "Shift+Tab"),
        "Wiki 建議",
    ),
    ShortcutSpec(
        "wikilink.close",
        "快速開啟與連結建議",
        "關閉 Wiki 連結建議",
        ("Esc",),
        "Wiki 建議",
    ),
    ShortcutSpec(
        "inline.commit",
        "預覽內編輯與標註",
        "儲存預覽內的編輯",
        ("Ctrl+Enter",),
        "預覽內編輯",
    ),
    ShortcutSpec(
        "inline.cancel",
        "預覽內編輯與標註",
        "取消預覽內的編輯",
        ("Esc",),
        "預覽內編輯",
    ),
    ShortcutSpec(
        "inline.paste_image",
        "預覽內編輯與標註",
        "貼上剪貼簿圖片",
        ("Ctrl+V",),
        "預覽內編輯",
    ),
    ShortcutSpec(
        "table.move",
        "預覽內編輯與標註",
        "移至下一格／上一格",
        ("Tab", "Shift+Tab"),
        "表格編輯",
    ),
    ShortcutSpec(
        "table.next_row",
        "預覽內編輯與標註",
        "移至同欄下一列",
        ("Enter",),
        "表格編輯",
    ),
    ShortcutSpec(
        "table.line_break",
        "預覽內編輯與標註",
        "在儲存格內插入換行",
        ("Shift+Enter",),
        "表格編輯",
    ),
    ShortcutSpec(
        "table.paste_grid",
        "預覽內編輯與標註",
        "貼入多格 TSV／試算表資料",
        ("Ctrl+V",),
        "表格編輯",
    ),
    ShortcutSpec(
        "annotation.commit_note",
        "預覽內編輯與標註",
        "儲存標註備註",
        ("Ctrl+Enter",),
        "標註備註",
    ),
    ShortcutSpec(
        "annotation.cancel_note",
        "預覽內編輯與標註",
        "取消編輯標註備註",
        ("Esc",),
        "標註備註",
    ),
    ShortcutSpec(
        "annotation.close_menu",
        "預覽內編輯與標註",
        "關閉目前的標註選單",
        ("Esc",),
        "預覽標註",
    ),
    ShortcutSpec(
        "annotation.delete",
        "預覽內編輯與標註",
        "刪除目前選取的標註",
        ("Delete",),
        "預覽標註",
    ),
    ShortcutSpec(
        "office.pointer_zoom",
        "檢視與工具",
        "累積滾輪輸入放大／縮小",
        ("Ctrl+滾輪",),
        "Office 視覺編輯",
    ),
    ShortcutSpec(
        "pdf.pointer_zoom",
        "PDF",
        "以游標位置放大／縮小",
        ("Ctrl+滾輪",),
        "PDF",
    ),
    ShortcutSpec(
        "pdf.pan",
        "PDF",
        "暫時使用手形工具拖曳移動",
        ("空白鍵+左鍵拖曳", "中鍵拖曳"),
        "PDF",
    ),
    ShortcutSpec(
        "pdf.cancel_gesture",
        "PDF",
        "取消區域快照或拖曳",
        ("Esc",),
        "PDF 拖曳／快照",
    ),
    ShortcutSpec(
        "pdf.copy",
        "PDF",
        "複製選取的文字",
        ("Ctrl+C", "Ctrl+Insert", "Copy 鍵"),
        "PDF 選取",
    ),
    ShortcutSpec(
        "pdf.highlight",
        "PDF",
        "螢光標記選取的文字",
        ("H",),
        "PDF 選取",
    ),
    ShortcutSpec(
        "pdf.undo_highlight",
        "PDF",
        "撤銷上一筆螢光標記",
        ("Ctrl+Z", "Alt+Backspace", "Undo 鍵"),
        "螢光筆模式",
    ),
    ShortcutSpec(
        "pdf.reading_ruler",
        "PDF",
        "切換閱讀尺；啟用後以 ↑↓ 移動",
        ("Alt+R",),
        "PDF",
    ),
    ShortcutSpec(
        "pdf.night_mode",
        "PDF",
        "循環切換夜間模式",
        ("Alt+N",),
        "PDF",
    ),
    ShortcutSpec(
        "pdf.dual_page",
        "PDF",
        "切換雙頁檢視",
        ("Alt+D",),
        "PDF",
    ),
    ShortcutSpec(
        "pdf.rotate",
        "PDF",
        "順時針或逆時針旋轉頁面 90°",
        ("Ctrl+Alt+Right", "Ctrl+Alt+Left"),
        "PDF",
    ),
    ShortcutSpec(
        "pdf.crop_margins",
        "PDF",
        "切換裁切白邊",
        ("Alt+M",),
        "PDF",
    ),
    ShortcutSpec(
        "pdf.thumbnails",
        "PDF",
        "切換頁面縮圖側欄",
        ("Alt+B",),
        "PDF",
    ),
    ShortcutSpec(
        "pdf.smart_jump",
        "PDF",
        "切換智慧跳轉懸停預覽；Alt+點擊可預覽參照",
        ("Alt+J",),
        "PDF",
    ),
    ShortcutSpec(
        "mermaid.delete",
        "Mermaid 視覺編輯",
        "刪除選取的節點或連線",
        ("Delete", "Backspace"),
        "Mermaid 畫布",
    ),
    ShortcutSpec(
        "mermaid.zoom_reset",
        "Mermaid 視覺編輯",
        "重設畫布縮放",
        ("Ctrl+0",),
        "Mermaid 畫布",
    ),
    ShortcutSpec(
        "mermaid.cancel_connect",
        "Mermaid 視覺編輯",
        "取消目前的連線操作",
        ("Esc",),
        "Mermaid 畫布",
    ),
    ShortcutSpec(
        "tags.create",
        "其他情境",
        "建立輸入的新標籤",
        ("Enter",),
        "管理標籤",
    ),
)


ALL_SHORTCUTS: tuple[ShortcutSpec, ...] = WINDOW_SHORTCUTS + CONTEXT_SHORTCUTS
GROUP_ORDER: tuple[str, ...] = (
    "文件",
    "編輯與搜尋",
    "分頁",
    "檢視與工具",
    "快速開啟與連結建議",
    "預覽內編輯與標註",
    "PDF",
    "Mermaid 視覺編輯",
    "其他情境",
)


def shortcut_by_id(command_id: str) -> ShortcutSpec:
    for spec in ALL_SHORTCUTS:
        if spec.command_id == command_id:
            return spec
    raise KeyError(command_id)


def grouped_shortcuts() -> tuple[tuple[str, tuple[ShortcutSpec, ...]], ...]:
    return tuple(
        (group, tuple(spec for spec in ALL_SHORTCUTS if spec.group == group))
        for group in GROUP_ORDER
    )
