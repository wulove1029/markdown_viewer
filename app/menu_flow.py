"""Menu bar, menu state, and context-menu orchestration delegated from MainWindow.

Window contract: owns menu/action attributes (`_view_menu`, `_theme_action`,
`_format_menu_actions`, native edit actions, and related hooks), the tab bar,
WYSIWYG view, editor buffer, and export/theme/recent-resource callbacks. The
original window methods remain callbacks, so shortcuts, the command palette,
and test doubles retain their existing names. QTextDocument stays the editor
source of truth: menu enablement reads the live editor document and does not
introduce a second buffer.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

from PySide6.QtCore import QPoint, QSettings
from PySide6.QtGui import QAction, QCursor
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWidgets import (
    QInputDialog,
    QMenu,
    QMessageBox,
    QWidget,
)

from . import edit_backend, session_state
from .attachments import import_attachment_file, markdown_attachment_link
from .editor_commands import supports_office
from .format_commands import commands_for
from .i18n import t
from .image_paste import import_image_file, markdown_image_link
from .recent_resources import (
    RecentResource,
    decode_recent_resources,
    encode_recent_resources,
    remember_recent_resource,
    resource_from_markdown,
)
from .settings_store import APP as _APP
from .settings_store import ORG as _ORG
from .shortcuts import shortcut_by_id
from .theme import apply_menu_theme
from .toolbar_utilities import UPDATE_CHECKING

_RECENT_RESOURCES_KEY = "recent_editor_resources"


def _window_qt(name: str, fallback):
    """Resolve Qt types through app.window so existing monkeypatches still apply."""
    module = sys.modules.get("app.window")
    if module is not None:
        value = getattr(module, name, None)
        if value is not None:
            return value
    return fallback


def _menu_cls():
    return _window_qt("QMenu", QMenu)


def _settings_cls():
    return _window_qt("QSettings", QSettings)


def _message_box():
    return _window_qt("QMessageBox", QMessageBox)


def _input_dialog():
    return _window_qt("QInputDialog", QInputDialog)


def build_menu_bar(self):
    # Shortcuts stay on the QShortcuts above; the menu shows them as hints
    # (text after \t) without re-registering, so there's no key conflict.
    bar = self.menuBar()

    def act(text, slot):
        action = QAction(text, self)
        action.triggered.connect(slot)
        return action

    def command_act(command_id, text):
        spec = shortcut_by_id(command_id)
        action = act(f"{text}\t{spec.menu_hint}", getattr(self, spec.handler))
        action.setData(command_id)
        action.setProperty("commandId", command_id)
        return action

    self._build_file_menu(bar, act, command_act)

    self._edit_menu = bar.addMenu(t("menu.edit"))
    self._source_edit_action = command_act(
        "edit.toggle", "原始 Markdown 編輯 / 預覽"
    )
    self._edit_menu.addAction(self._source_edit_action)
    self._source_split_action = command_act(
        "edit.split", "原始 Markdown 並排編輯 / 預覽"
    )
    self._edit_menu.addAction(self._source_split_action)
    self._edit_menu.addAction(command_act("edit.save", "儲存"))
    self._office_edit_action = command_act(
        "edit.toggle_wysiwyg", "Office 視覺編輯 / 預覽"
    )
    self._edit_menu.addAction(self._office_edit_action)
    self._edit_menu.addSeparator()
    self._undo_action = act(
        "復原\tCtrl+Z", lambda: self._run_native_editor_command("undo")
    )
    self._redo_action = act(
        "重做\tCtrl+Y", lambda: self._run_native_editor_command("redo")
    )
    self._cut_action = act(
        "剪下\tCtrl+X", lambda: self._run_native_editor_command("cut")
    )
    self._copy_action = act(
        "複製\tCtrl+C", lambda: self._run_native_editor_command("copy")
    )
    self._paste_action = act(
        "貼上\tCtrl+V", lambda: self._run_native_editor_command("paste")
    )
    self._select_all_action = act(
        "全選\tCtrl+A", lambda: self._run_native_editor_command("select_all")
    )
    self._edit_menu.addActions((self._undo_action, self._redo_action))
    self._edit_menu.addSeparator()
    self._edit_menu.addActions(
        (
            self._cut_action,
            self._copy_action,
            self._paste_action,
            self._select_all_action,
        )
    )
    self._edit_menu.addSeparator()
    self._edit_menu.addAction(command_act("search.current", "尋找 / 取代"))
    self._edit_menu.addAction(command_act("search.library", "搜尋所有文件庫"))
    self._edit_menu.addAction(command_act("search.replace_library", "跨文件取代"))
    self._edit_menu.aboutToShow.connect(self._update_native_edit_actions)

    self._build_format_menu(bar, act)

    view_menu = bar.addMenu(t("menu.view"))
    self._view_menu = view_menu
    view_menu.addAction(act("切換側邊欄", self._toggle_sidebar))
    view_menu.addAction(self._properties_dock.toggleViewAction())
    view_menu.addAction(command_act("view.graph", "筆記關聯圖"))
    view_menu.addSeparator()
    self._reading_back_action = command_act("reading.history_back", "閱讀上一頁")
    self._reading_forward_action = command_act("reading.history_forward", "閱讀下一頁")
    view_menu.addAction(self._reading_back_action)
    view_menu.addAction(self._reading_forward_action)
    view_menu.addSeparator()
    view_menu.addAction(command_act("view.zoom_in", "放大"))
    view_menu.addAction(command_act("view.zoom_out", "縮小"))
    view_menu.addAction(command_act("view.zoom_reset", "重設縮放"))
    view_menu.addSeparator()
    view_menu.addAction(command_act("nav.heading_jump", "跳至標題…"))
    self._reading_focus_action = command_act("view.reading_focus", "閱讀段落聚焦")
    self._reading_focus_action.setCheckable(True)
    view_menu.addAction(self._reading_focus_action)
    view_menu.addAction(command_act("view.expand_sections", "展開全部章節"))
    view_menu.addAction(command_act("view.collapse_sections", "摺疊全部章節"))
    self._bionic_reading_action = command_act("view.bionic_reading", "仿生閱讀")
    self._bionic_reading_action.setCheckable(True)
    view_menu.addAction(self._bionic_reading_action)
    self._preview_minimap_action = command_act("view.preview_minimap", "預覽縮圖導覽")
    self._preview_minimap_action.setCheckable(True)
    view_menu.addAction(self._preview_minimap_action)
    from .reading_enhance import load_enhance_prefs

    enhance_prefs = load_enhance_prefs()
    self._bionic_reading_action.setChecked(enhance_prefs.bionic)
    self._preview_minimap_action.setChecked(enhance_prefs.minimap)
    view_menu.addSeparator()
    self._compare_toggle_action = command_act(
        "view.compare_toggle", "切換右側對照視窗"
    )
    view_menu.addAction(self._compare_toggle_action)
    self._compare_close_action = act("關閉右側對照視窗", self._close_compare_pane)
    self._compare_close_action.setEnabled(False)
    view_menu.addAction(self._compare_close_action)
    view_menu.addAction(command_act("view.compare_focus", "切換對照窗格焦點"))
    view_menu.addAction(act("切換自動參照（Portal）", self._toggle_portal_mode))
    view_menu.addAction(act("綁定目前章節到對照位置", self._bind_portal_reference))
    view_menu.addSeparator()
    view_menu.addAction(act("加入閱讀清單", self._add_current_to_reading_list))
    view_menu.addAction(act("切換待讀／已讀", self._toggle_current_reading_list_item))
    view_menu.addAction(act("從閱讀清單移除", self._remove_current_reading_list_item))
    view_menu.addSeparator()
    self._speech_toggle_action = command_act("speech.toggle", t("speech.menu.toggle"))
    self._speech_stop_action = command_act("speech.stop", t("speech.menu.stop"))
    self._speech_rate_action = command_act("speech.rate", t("speech.menu.rate"))
    view_menu.addAction(self._speech_toggle_action)
    view_menu.addAction(self._speech_stop_action)
    view_menu.addAction(self._speech_rate_action)
    view_menu.addSeparator()
    view_menu.addAction(command_act("tabs.next", "下一個分頁"))
    view_menu.addAction(command_act("tabs.previous", "上一個分頁"))
    view_menu.addAction(command_act("tabs.close", "關閉分頁"))
    view_menu.addSeparator()
    self._theme_action = act("切換深色模式", self._toggle_theme)
    view_menu.addAction(self._theme_action)
    view_menu.addAction(
        act("顯示 / 隱藏旁註卡片", self._toggle_annotation_side_notes)
    )
    view_menu.addSeparator()
    self._build_agent_watch_menu(view_menu, act)

    tools_menu = bar.addMenu(t("menu.tools"))
    tools_menu.addAction(
        command_act("tools.mermaid_workspace", "Mermaid 工作區...")
    )
    tools_menu.addAction(act("編輯 Mermaid 圖表...", self._edit_mermaid_diagram))
    tools_menu.addAction(act("插入 Mermaid 圖表...", self._insert_mermaid_diagram))
    tools_menu.addSeparator()
    tools_menu.addAction(act("複製 Tangram 連結", self._copy_tangram_link))
    tools_menu.addAction(act("在 Tangram 中開啟", self._open_in_tangram))

    settings_menu = bar.addMenu(t("menu.settings"))
    settings_menu.addAction(act(t("menu.settings.preferences"), self._open_preferences))
    settings_menu.addAction(
        act("PDF 註解作者…", self._edit_pdf_annotation_author)
    )

    help_menu = bar.addMenu(t("menu.help"))
    help_menu.addAction(act("鍵盤快捷鍵…", self._show_shortcuts))
    from . import diagnostics
    help_menu.addAction(
        act(t("menu.help.export_diagnostics"), lambda: diagnostics.export_dialog(self))
    )
    self._update_action = act("檢查更新…", self._on_update_button_clicked)
    self._update_action.setEnabled(
        self._toolbar_utilities.update_state != UPDATE_CHECKING
    )
    help_menu.addAction(self._update_action)
    help_menu.addAction(act("關於 Markdown Viewer", self._show_about))


def build_file_menu(self, bar, act, command_act):
    file_menu = bar.addMenu(t("menu.file"))
    file_menu.addAction("未命名草稿", lambda: self._new_draft())
    file_menu.addAction(command_act("file.new", "新增筆記…"))
    file_menu.addAction(command_act("file.open", "開啟…"))
    file_menu.addAction(command_act("file.quick_open", "快速開啟…"))
    file_menu.addAction(command_act("file.daily_note", "開啟今日筆記"))
    file_menu.addAction(act(
        "待復原草稿…",
        lambda: session_state.show_pending_recovery(self, notify_empty=True),
    ))
    file_menu.addAction(act("重新載入", self._reload_current))
    file_menu.addSeparator()
    file_menu.addAction(command_act("file.export_pdf", t("menu.file.export_pdf")))
    file_menu.addAction(act(t("menu.file.export_ppt"), self._export_pptx))
    file_menu.addAction(act(t("menu.file.export_word"), self._export_docx))
    file_menu.addAction(act(t("menu.file.export_html"), self._export_html))
    file_menu.addAction(
        act(t("menu.file.export_html_portable"), self._export_html_portable)
    )
    file_menu.addSeparator()
    file_menu.addAction(act("離開", self.close))


def build_format_menu(self, bar, act):
    self._format_menu = bar.addMenu(t("menu.format"))
    group_labels = {
        "text": "文字",
        "heading": "標題",
        "structure": "段落與清單",
        "code": "程式碼",
        "insert": "插入",
        "resource": "資源",
        "math": "公式",
        "reference": "參照",
    }
    group_menus = {
        group: self._format_menu.addMenu(label)
        for group, label in group_labels.items()
    }
    self._format_menu_actions = {}
    shortcut_command_ids = {
        "bold": "edit.bold",
        "italic": "edit.italic",
        "link": "edit.link",
        "ordered_list": "edit.ordered_list",
        "bullet_list": "edit.bullet_list",
    }
    for command in commands_for("toolbar"):
        label = command.title
        if command.shortcut:
            label += f"\t{command.shortcut}"
        action = act(
            label,
            lambda _checked=False, aid=command.action_id: (
                self._apply_format_action(aid)
            ),
        )
        command_id = shortcut_command_ids.get(
            command.action_id, command.action_id
        )
        action.setData(command_id)
        action.setProperty("commandId", command_id)
        action.setProperty("formatAction", command.action_id)
        action.setCheckable(
            command.action_id
            in {
                "bold", "italic", "strikethrough", "h1", "h2", "h3",
                "bullet_list", "ordered_list", "task_list", "quote",
                "inline_code", "wikilink", "highlight",
            }
        )
        group_menus[command.group].addAction(action)
        self._format_menu_actions[command.action_id] = action
    resource_menu = group_menus["resource"]
    resource_menu.addSeparator()
    resource_menu.addAction(act("插入範本…", self._insert_template))
    resource_menu.addAction(act("加入附件…", self._insert_attachment_via_dialog))
    resource_menu.addAction(act("最近使用的資源…", self._insert_recent_resource))
    self._format_menu.aboutToShow.connect(self._update_format_menu_actions)


def update_native_edit_actions(self) -> None:
    editing = self._edit_mode
    markdown_available = bool(
        self._current_file and self._current_kind == "markdown"
    )
    self._source_edit_action.setEnabled(markdown_available)
    self._source_split_action.setEnabled(markdown_available)
    self._office_edit_action.setEnabled(markdown_available)
    if (
        editing
        and self._active_edit_backend == edit_backend.WYSIWYG_BACKEND
    ):
        for action in (
            self._undo_action,
            self._redo_action,
            self._cut_action,
            self._copy_action,
            self._paste_action,
            self._select_all_action,
        ):
            action.setEnabled(self._wysiwyg_view is not None)
        return
    document = self._editor.document()
    self._undo_action.setEnabled(editing and document.isUndoAvailable())
    self._redo_action.setEnabled(editing and document.isRedoAvailable())
    has_selection = editing and self._editor.textCursor().hasSelection()
    self._cut_action.setEnabled(has_selection)
    self._copy_action.setEnabled(has_selection)
    self._paste_action.setEnabled(editing and self._editor.canPaste())
    self._select_all_action.setEnabled(editing and not document.isEmpty())


def run_native_editor_command(self, command):
    if not self._edit_mode:
        return
    if self._active_edit_backend == edit_backend.WYSIWYG_BACKEND:
        view = self._wysiwyg_view
        if view is None:
            return
        if command in {"undo", "redo"}:
            view.run_command(command)
        else:
            action = {
                "cut": QWebEnginePage.WebAction.Cut,
                "copy": QWebEnginePage.WebAction.Copy,
                "paste": QWebEnginePage.WebAction.Paste,
                "select_all": QWebEnginePage.WebAction.SelectAll,
            }[command]
            view.page().triggerAction(action)
        return
    method = "selectAll" if command == "select_all" else command
    getattr(self._editor, method)()


def update_format_menu_actions(self) -> None:
    enabled = self._edit_mode and self._current_kind == "markdown"
    office = self._active_edit_backend == edit_backend.WYSIWYG_BACKEND
    self._format_menu.setEnabled(enabled)
    for command, action in self._format_menu_actions.items():
        supported = not office or supports_office(command)
        action.setEnabled(enabled and supported)
        action.setToolTip(
            "" if supported else "請切換至 Markdown 編輯使用此命令"
        )


def on_format_context_changed(self, action_ids) -> None:
    active = set(action_ids)
    self._format_toolbar.set_active_actions(active)
    for action_id, action in getattr(
        self, "_format_menu_actions", {}
    ).items():
        action.setChecked(action_id in active)


def refresh_theme_action(self) -> None:
    theme_action_text = (
        "切換為淺色模式" if self._theme_name == "dark" else "切換為深色模式"
    )
    self._theme_action.setText(theme_action_text)


def refresh_update_action(self, state: str) -> None:
    if hasattr(self, "_update_action"):
        # Only a check has nothing to re-open; during a download the entry
        # point re-shows the hidden progress window.
        self._update_action.setEnabled(state != UPDATE_CHECKING)


def recent_resource_entries() -> list[RecentResource]:
    raw = _settings_cls()(_ORG, _APP).value(_RECENT_RESOURCES_KEY, "") or ""
    return decode_recent_resources(raw)


def record_recent_resource(self, markdown_link: str) -> None:
    record = resource_from_markdown(
        markdown_link, self._editor.document_path()
    )
    if record is None:
        return
    resources = remember_recent_resource(
        self._recent_resource_entries(), record, 10
    )
    _settings_cls()(_ORG, _APP).setValue(
        _RECENT_RESOURCES_KEY, encode_recent_resources(resources)
    )


def insert_recent_resource(self, _checked=False) -> None:
    if not self._resources_available():
        return
    if not (self._edit_mode and self._current_kind == "markdown"):
        return
    resources = self._recent_resource_entries()
    message_box = _message_box()
    if not resources:
        message_box.information(
            self, "最近資源", "目前還沒有最近使用的圖片或附件。"
        )
        return
    labels = [resource.display_text for resource in resources]
    choice, ok = _input_dialog().getItem(
        self,
        "最近資源",
        "選擇要再次插入的資源：",
        labels,
        0,
        False,
    )
    if not ok:
        return
    resource = resources[labels.index(choice)]
    link = resource.markdown_link
    if not resource.absolute_path:
        message_box.information(
            self,
            "舊版資源紀錄",
            "這筆舊紀錄沒有來源位置，無法保證跨筆記連結正確。\n"
            "請改用「加入附件」或「圖片」重新選擇檔案。",
        )
        return
    if resource.absolute_path:
        source = Path(resource.absolute_path)
        if not source.is_file():
            message_box.warning(
                self,
                "找不到資源",
                f"原始資源已移動或刪除：\n{source}",
            )
            return
        try:
            if resource.kind == "image":
                relative = import_image_file(source, self._current_file)
                link = markdown_image_link(relative, resource.label)
            else:
                relative = import_attachment_file(source, self._current_file)
                link = markdown_attachment_link(relative, resource.label)
        except (OSError, ValueError) as exc:
            message_box.warning(
                self, "插入資源失敗", f"無法匯入資源：\n{exc}"
            )
            return
    self._insert_at_active_caret(link)
    # Keep the selected record's canonical source instead of recording the
    # freshly copied per-note asset as a second history entry.
    resources = remember_recent_resource(resources, resource, 10)
    _settings_cls()(_ORG, _APP).setValue(
        _RECENT_RESOURCES_KEY, encode_recent_resources(resources)
    )


def show_wysiwyg_export_menu(self) -> None:
    view = self._wysiwyg_view
    if view is None:
        return
    menu = _menu_cls()(self)
    apply_menu_theme(menu, self._theme)
    menu.addAction(t("menu.file.export_pdf"), self._export_pdf)
    menu.addAction(t("menu.export.powerpoint"), self._export_pptx)
    menu.addAction(t("menu.file.export_word"), self._export_docx)
    menu.addAction(t("menu.file.export_html"), self._export_html)
    menu.addAction(t("menu.file.export_html_portable"), self._export_html_portable)

    generation = getattr(view, "_generation", None)
    anchor_script = """
            (function () {
              var toolbar = document.querySelector('.vditor-toolbar');
              if (!toolbar) return null;
              var button = toolbar.querySelector('[data-type="export"]');
              if (!button) return null;
              var rect = button.getBoundingClientRect();
              return JSON.stringify({x: rect.left, y: rect.bottom});
            })();
        """

    def _show_at_anchor(result=None) -> None:
        if (
            self._wysiwyg_view is not view
            or self._active_edit_backend != edit_backend.WYSIWYG_BACKEND
            or (
                generation is not None
                and getattr(view, "_generation", None) != generation
            )
        ):
            return
        anchor = result
        if isinstance(result, str):
            try:
                anchor = json.loads(result)
            except (TypeError, ValueError):
                anchor = None
        local_pos = None
        if isinstance(anchor, dict):
            try:
                local_pos = self._wysiwyg_client_point_to_local(
                    view, float(anchor["x"]), float(anchor["y"])
                )
            except (KeyError, TypeError, ValueError, OverflowError):
                local_pos = None
        if local_pos is None:
            # Compatibility fallback for an older/custom Vditor DOM: the
            # toolbar action originates under the pointer, which is a much
            # better anchor than the old fixed centre-of-view coordinate.
            cursor_pos = view.mapFromGlobal(QCursor.pos())
            if view.rect().contains(cursor_pos):
                local_pos = cursor_pos
            else:
                toolbar_bottom = self._wysiwyg_client_point_to_local(
                    view, 0, 38
                ).y()
                local_pos = QPoint(
                    max(0, view.width() - menu.sizeHint().width()),
                    toolbar_bottom,
                )
        menu.exec(view.mapToGlobal(local_pos))

    page = view.page()
    run_javascript = getattr(page, "runJavaScript", None)
    if not callable(run_javascript):
        _show_at_anchor()
        return
    try:
        run_javascript(anchor_script, _show_at_anchor)
    except TypeError:
        # Lightweight/older page doubles may expose only the one-argument
        # overload. Keep the menu usable without changing the bridge API.
        _show_at_anchor()


def wysiwyg_client_point_to_local(
    self, view: QWidget, x: float, y: float
) -> QPoint:
    """Map JavaScript client coordinates into QWebEngineView coordinates.

    ``clientX/clientY`` and ``getBoundingClientRect`` are expressed in CSS
    pixels. QWebEngine's page zoom scales those pixels inside the widget;
    Qt's local coordinates are already device-independent, so the screen
    device-pixel ratio must not be applied a second time.
    """
    factor = self._content_zoom
    try:
        zoom_factor = getattr(view.page(), "zoomFactor", None)
        if callable(zoom_factor):
            factor = float(zoom_factor())
        else:
            factor = float(factor)
    except (TypeError, ValueError, RuntimeError):
        factor = 1.0
    if not math.isfinite(factor) or factor <= 0:
        factor = 1.0
    try:
        local = QPoint(round(float(x) * factor), round(float(y) * factor))
    except (TypeError, ValueError, OverflowError):
        local = QPoint()
    bounds = view.rect()
    if not bounds.isEmpty():
        local.setX(max(bounds.left(), min(local.x(), bounds.right())))
        local.setY(max(bounds.top(), min(local.y(), bounds.bottom())))
    return local


def on_wysiwyg_context_menu(self, x: int, y: int) -> None:
    view = self._wysiwyg_view
    if view is None:
        return
    page = view.page()
    menu = _menu_cls()(self)
    apply_menu_theme(menu, self._theme)

    copy_act = page.action(QWebEnginePage.WebAction.Copy)
    copy_act.setText("複製")
    menu.addAction(copy_act)
    paste_act = page.action(QWebEnginePage.WebAction.Paste)
    paste_act.setText("貼上")
    menu.addAction(paste_act)
    paste_plain_act = page.action(QWebEnginePage.WebAction.PasteAndMatchStyle)
    paste_plain_act.setText("貼上為純文字")
    menu.addAction(paste_plain_act)

    menu.addSeparator()
    export_pdf_act = menu.addAction(t("menu.file.export_pdf"))
    export_pdf_act.triggered.connect(self._export_pdf)
    export_docx_act = menu.addAction(t("menu.file.export_word"))
    export_docx_act.triggered.connect(self._export_docx)
    export_html_act = menu.addAction(t("menu.file.export_html"))
    export_html_act.triggered.connect(self._export_html)
    export_portable_act = menu.addAction(t("menu.file.export_html_portable"))
    export_portable_act.triggered.connect(self._export_html_portable)

    menu.addSeparator()
    insert_image_act = menu.addAction("插入圖片…")
    insert_image_act.triggered.connect(self._wysiwyg_insert_image)
    reveal_act = menu.addAction("在資料夾中顯示")
    reveal_act.setEnabled(bool(self._current_file))
    reveal_act.triggered.connect(
        lambda _checked=False: self._reveal_path(self._current_file)
    )
    menu.addAction(reveal_act)

    local_pos = self._wysiwyg_client_point_to_local(view, x, y)
    menu.exec(view.mapToGlobal(local_pos))


def show_tab_context_menu(self, pos):
    idx = self._tab_bar.tabAt(pos)
    if idx < 0:
        return
    menu = self._build_tab_context_menu(idx)
    menu.exec(self._tab_bar.mapToGlobal(pos))


def build_tab_context_menu(self, idx: int):
    menu = _menu_cls()(self._tab_bar)
    apply_menu_theme(menu, self._theme)
    if idx < 0 or idx >= self._tab_bar.count():
        return menu
    key = str(self._tab_bar.tabData(idx) or "")

    pinned = bool(self._tab_state.get(key, {}).get("pinned"))
    pin_action = menu.addAction("取消固定分頁" if pinned else "固定分頁")
    pin_action.triggered.connect(
        lambda _checked=False, path=key: self._toggle_tab_pin(path)
    )
    close_action = menu.addAction("關閉分頁")
    close_action.setEnabled(not pinned)
    close_action.triggered.connect(
        lambda _checked=False, path=key: self._close_tab_by_path(path)
    )

    close_others_action = menu.addAction("關閉其他分頁")
    close_others_action.setEnabled(self._tab_bar.count() > 1)
    close_others_action.triggered.connect(
        lambda _checked=False, path=key: self._close_other_tabs(path)
    )

    close_right_action = menu.addAction("關閉右側分頁")
    close_right_action.setEnabled(idx < self._tab_bar.count() - 1)
    close_right_action.triggered.connect(
        lambda _checked=False, path=key: self._close_tabs_to_right(path)
    )

    menu.addSeparator()
    compare_action = menu.addAction("在右側對照開啟")
    compare_action.triggered.connect(
        lambda _checked=False, path=key: self._open_tab_in_compare(path)
    )
    detach_action = menu.addAction("移至新視窗")
    detach_action.setEnabled(self._can_detach_tab(idx))
    detach_action.triggered.connect(
        lambda _checked=False, path=key: self._detach_tab_by_path(path)
    )
    return menu


def build_agent_watch_menu(self, menu, act) -> None:
    from .agent_watchdog import (
        KEY_AUTOSTART,
        KEY_ENABLED,
        KEY_TOAST_STUCK,
        KEY_TOAST_WAITING,
        WatchdogConfig,
    )

    self._agent_watcher = None
    self._agents_dock = None
    self._agent_badge = None
    config = WatchdogConfig.load()

    def toggle(text, key, value):
        action = act(
            text,
            lambda checked=False, k=key: self._set_agent_setting(k, checked),
        )
        action.setCheckable(True)
        action.setChecked(value)
        return action

    self._agents_panel_action = act("AI Agents 面板", self._toggle_agents_panel)
    self._agents_panel_action.setCheckable(True)
    menu.addAction(self._agents_panel_action)
    spec = shortcut_by_id("view.agents_only")
    self._agents_only_action = act(
        f"只顯示 AI Agents\t{spec.menu_hint}", self._toggle_agents_only
    )
    self._agents_only_action.setCheckable(True)
    self._agents_only_action.setData(spec.command_id)
    self._agents_only_action.setProperty("commandId", spec.command_id)
    menu.addAction(self._agents_only_action)
    self._agent_enable_action = toggle(
        "啟用 Agent 監看", KEY_ENABLED, config.enabled
    )
    menu.addAction(self._agent_enable_action)
    menu.addAction(toggle(
        "等待回覆時通知（只在閱讀器開著時通知）",
        KEY_TOAST_WAITING, config.toast_waiting))
    menu.addAction(toggle(
        "可能卡住時通知（只在閱讀器開著時通知）",
        KEY_TOAST_STUCK, config.toast_stuck))
    menu.addAction(toggle(
        "連不到時自動啟動 Watchdog", KEY_AUTOSTART, config.autostart))
    menu.addAction(act("變更 Watchdog 連接埠…", self._change_watchdog_port))
