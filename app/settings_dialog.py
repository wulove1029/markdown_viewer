"""Tabbed preferences dialog that consolidates all user settings.

All QSettings keys used here **must** match the keys already written by the
scattered settings code in ``window.py`` so that older configurations migrate
seamlessly.  Do **not** rename any key.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QPageSize
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .document_libraries import (
    EXCLUDED_FOLDERS_KEY,
    DocumentLibraryStore,
)
from .edit_backend import (
    DEFAULT_BACKEND,
    PREVIEW_DOUBLE_CLICK_DEFAULT,
    PREVIEW_DOUBLE_CLICK_INLINE,
    PREVIEW_DOUBLE_CLICK_WYSIWYG,
    SPLIT_BACKEND,
    WYSIWYG_BACKEND,
    normalize_backend,
    normalize_preview_double_click,
)
from .edit_backend import (
    PREVIEW_DOUBLE_CLICK_SETTINGS_KEY as PREVIEW_DOUBLE_CLICK_KEY,
)
from .edit_backend import (
    SETTINGS_KEY as EDIT_BACKEND_KEY,
)
from .i18n import (
    UI_LANGUAGE_KEY,
    normalize_ui_language_setting,
    t,
)
from .link_preview import HOVER_MODE_KEY, load_hover_mode, save_hover_mode
from .note_templates import default_subfolder
from .reading_style import (
    FONTS,
    LETTER_SPACING_DEFAULT,
    LETTER_SPACING_MAX,
    LETTER_SPACING_MIN,
    PAPER_PALETTES,
    ReadingPreferences,
    load_reading_preferences,
    normalize_reading_preferences,
    preset_preferences,
)
from .secret_store import STORAGE_PREFIX, load_deepl_key, save_deepl_key
from .settings_store import APP as _APP

# ── constants (must match window.py originals) ──────────────────────────
from .settings_store import ORG as _ORG
from .tangram_links import (
    DEFAULT_TANGRAM_BASE_URL,
    TANGRAM_BASE_URL_KEY,
    normalize_tangram_base_url,
)
from .translate import (
    DEEPL_KEY,
    PROVIDER_KEY,
    PROVIDERS,
    TARGET_KEY,
    TARGETS,
    normalize_provider,
    normalize_target,
    provider_info,
)
from .version import VERSION

_ZOOM_OPTIONS: list[int] = [80, 90, 100, 110, 125, 150, 175, 200]

_PDF_SIZE_CHOICES: list[tuple[str, str]] = [
    ("A4", "A4"),
    ("A3", "A3"),
    ("Letter", "Letter（美規信紙）"),
    ("Legal", "Legal（美規法律）"),
    ("single", "單一長頁（不分頁）"),
]

_ORIENT_CHOICES: list[tuple[str, str]] = [
    ("portrait", "直向"),
    ("landscape", "橫向"),
]


# ── helper ──────────────────────────────────────────────────────────────

def _bool_from_qsettings(value: Any, default: bool = True) -> bool:
    """Interpret a QSettings value that might be a bool or a string."""
    if isinstance(value, bool):
        return value
    return str(value).lower() not in ("0", "false", "no", "off")


# ── dialog ──────────────────────────────────────────────────────────────

class SettingsDialog(QDialog):
    """Modal preferences with scrollable pages and always-visible actions.

    After ``exec()`` returns ``Accepted``, the caller should read back
    :pyattr:`results` – a dict of *changed* settings – and apply them.
    """

    def __init__(self, parent: QWidget | None = None, *,
                 current_theme: str = "light",
                 current_zoom: float = 1.0):
        super().__init__(parent)
        self.setWindowTitle(t("settings.title"))
        self.setMinimumWidth(480)
        self.resize(680, 560)
        self.results: dict[str, Any] = {}

        self._current_theme = current_theme
        self._current_zoom = current_zoom
        self._updating_reading = False

        settings = QSettings(_ORG, _APP)

        root = QVBoxLayout(self)

        tabs = QTabWidget(self)
        for page, title in (
            (self._build_appearance_tab(settings), t("settings.tab.appearance")),
            (self._build_reading_tab(settings), t("settings.tab.reading")),
            (self._build_export_tab(settings), t("settings.tab.export")),
            (self._build_behavior_tab(settings), t("settings.tab.behavior")),
            (self._build_translate_tab(settings), t("settings.tab.translate")),
            (self._build_about_tab(), t("settings.tab.about")),
        ):
            scroll = QScrollArea()
            scroll.setObjectName("preferencesScroll")
            scroll.viewport().setObjectName("preferencesViewport")
            page.setObjectName("preferencesPage")
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            # Inherit the themed dialog pane instead of painting a white base.
            scroll.setAutoFillBackground(False)
            scroll.viewport().setAutoFillBackground(False)
            page.setAutoFillBackground(False)
            tabs.addTab(scroll, title)
        root.addWidget(tabs, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(t("settings.ok"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(t("settings.cancel"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        from .accessibility import apply_widget_tab_order

        self.setAccessibleName(t("a11y.settings.dialog"))

        apply_widget_tab_order(tabs, buttons)

    # ── tab builders ────────────────────────────────────────────────────

    def _build_appearance_tab(self, settings: QSettings) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(16, 16, 16, 16)

        # Theme
        self._theme_combo = QComboBox()
        self._theme_combo.addItem(t("settings.theme.light"), "light")
        self._theme_combo.addItem(t("settings.theme.dark"), "dark")
        self._theme_combo.setCurrentIndex(
            1 if self._current_theme == "dark" else 0,
        )
        form.addRow(t("settings.theme"), self._theme_combo)

        # Default zoom
        self._zoom_combo = QComboBox()
        for pct in _ZOOM_OPTIONS:
            self._zoom_combo.addItem(f"{pct}%", pct / 100)
        # Show the nearest stop rather than silently pretending 100%: an
        # off-stop value would otherwise be hidden from the user and then
        # overwritten by the displayed one on OK.
        zoom_idx = min(
            range(self._zoom_combo.count()),
            key=lambda i: abs(self._zoom_combo.itemData(i) - self._current_zoom),
        )
        self._zoom_combo.setCurrentIndex(zoom_idx)
        form.addRow(t("settings.zoom"), self._zoom_combo)

        self._language_combo = QComboBox()
        self._language_combo.setObjectName("uiLanguageCombo")
        self._language_combo.addItem(t("settings.language.system"), "system")
        self._language_combo.addItem(t("settings.language.zh_tw"), "zh-TW")
        self._language_combo.addItem(t("settings.language.en"), "en")
        stored_language = normalize_ui_language_setting(
            settings.value(UI_LANGUAGE_KEY, "system")
        )
        language_index = self._language_combo.findData(stored_language)
        self._language_combo.setCurrentIndex(max(language_index, 0))
        form.addRow(t("settings.language"), self._language_combo)
        language_hint = QLabel(t("settings.language.restart"))
        language_hint.setWordWrap(True)
        language_hint.setObjectName("uiLanguageRestartHint")
        form.addRow(language_hint)

        hint = QLabel(t("settings.appearance.hint"))
        hint.setWordWrap(True)
        form.addRow(hint)
        self._theme_combo.currentIndexChanged.connect(self._update_reading_preview)
        return page

    def _build_reading_tab(self, settings: QSettings) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(16, 16, 16, 16)
        form.setVerticalSpacing(12)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        preferences = load_reading_preferences(settings)

        self._reading_preset_combo = QComboBox()
        for label, value in (("舒適｜長文與日常閱讀", "comfortable"),
                             ("緊湊｜較多內容同時呈現", "compact"),
                             ("寬版｜表格與參考文件", "wide"), ("自訂", "custom")):
            self._reading_preset_combo.addItem(label, value)
        form.addRow("閱讀預設", self._reading_preset_combo)

        self._reading_font_combo = QComboBox()
        for label, value in (("繁中黑體", "sans"), ("繁中明體", "serif"), ("系統字體", "system")):
            self._reading_font_combo.addItem(label, value)
        form.addRow("內文字體", self._reading_font_combo)

        self._reading_font_size_spin = QSpinBox()
        self._reading_font_size_spin.setRange(14, 28)
        self._reading_font_size_spin.setSuffix(" px")
        form.addRow("內文字級", self._reading_font_size_spin)

        self._reading_width_combo = QComboBox()
        for label, value in (("舒適（860 px）", "comfortable"), ("寬版（1200 px）", "wide"),
                             ("填滿視窗", "full"), ("緊湊（760 px）", "compact"), ("自訂", "custom")):
            self._reading_width_combo.addItem(label, value)
        self._reading_width_spin = QSpinBox()
        self._reading_width_spin.setRange(400, 1800)
        self._reading_width_spin.setSingleStep(20)
        self._reading_width_spin.setSuffix(" px")
        form.addRow("內容寬度", self._reading_control_row(
            self._reading_width_combo, self._reading_width_spin))

        self._reading_spacing_combo = QComboBox()
        for label, value in (("緊湊（1.60 倍）", "compact"), ("舒適（1.85 倍）", "comfortable"),
                             ("寬鬆（2.10 倍）", "relaxed"), ("自訂", "custom")):
            self._reading_spacing_combo.addItem(label, value)
        self._reading_line_height_spin = QDoubleSpinBox()
        self._reading_line_height_spin.setRange(1.35, 2.4)
        self._reading_line_height_spin.setSingleStep(0.05)
        self._reading_line_height_spin.setDecimals(2)
        self._reading_line_height_spin.setSuffix(" 倍")
        form.addRow("行高", self._reading_control_row(
            self._reading_spacing_combo, self._reading_line_height_spin))

        self._reading_paragraph_spin = QDoubleSpinBox()
        self._reading_paragraph_spin.setRange(0.4, 1.6)
        self._reading_paragraph_spin.setSingleStep(0.05)
        self._reading_paragraph_spin.setDecimals(2)
        self._reading_paragraph_spin.setSuffix(" 倍字級")
        form.addRow("段落間距", self._reading_paragraph_spin)

        self._reading_letter_spacing_spin = QDoubleSpinBox()
        self._reading_letter_spacing_spin.setRange(LETTER_SPACING_MIN, LETTER_SPACING_MAX)
        self._reading_letter_spacing_spin.setSingleStep(0.01)
        self._reading_letter_spacing_spin.setDecimals(3)
        self._reading_letter_spacing_spin.setSuffix(" em")
        self._reading_letter_spacing_reset = QPushButton("重設")
        self._reading_letter_spacing_reset.clicked.connect(self._reset_letter_spacing)
        form.addRow("字距", self._reading_control_row(
            self._reading_letter_spacing_spin, self._reading_letter_spacing_reset))

        self._reading_paper_combo = QComboBox()
        self._reading_paper_combo.addItem("跟隨介面主題", "follow")
        self._reading_paper_combo.addItem("暖色紙張（日間／夜間自動配色）", "warm")
        self._reading_paper_combo.addItem("護眼綠", "eye_care")
        self._reading_paper_combo.addItem("柔和灰", "soft_gray")
        self._reading_paper_combo.addItem("低對比暗黑", "low_contrast_dark")
        form.addRow("紙張色彩", self._reading_paper_combo)

        self._link_hover_combo = QComboBox()
        self._link_hover_combo.addItem("Ctrl + 懸停", "ctrl")
        self._link_hover_combo.addItem("直接懸停", "hover")
        self._link_hover_combo.addItem("關閉", "off")
        hover_index = self._link_hover_combo.findData(load_hover_mode(settings))
        self._link_hover_combo.setCurrentIndex(max(0, hover_index))
        form.addRow("連結預覽", self._link_hover_combo)

        self._reading_sample = QLabel()
        self._reading_sample.setObjectName("readingSample")
        self._reading_sample.setWordWrap(True)
        self._reading_sample.setTextFormat(Qt.TextFormat.RichText)
        self._reading_sample.setMinimumHeight(124)
        self._reading_sample.setMargin(16)
        self._reading_sample.setAccessibleName("閱讀字體與紙張色彩預覽")
        form.addRow(self._reading_sample)
        hint = QLabel("樣文預覽字體與配色；按「確定」後套用完整排版。寬度包含左右留白，窄視窗會自動縮小。僅調整螢幕閱讀，不改變文件內容或匯出排版。")
        hint.setWordWrap(True)
        form.addRow(hint)

        for widget, name in (
            (self._reading_preset_combo, "閱讀預設"), (self._reading_font_combo, "內文字體"),
            (self._reading_font_size_spin, "內文字級"), (self._reading_width_combo, "內容寬度"),
            (self._reading_width_spin, "自訂內容寬度"), (self._reading_spacing_combo, "行高"),
            (self._reading_line_height_spin, "自訂行高"),
            (self._reading_paragraph_spin, "段落間距"),
            (self._reading_letter_spacing_spin, "字距"),
            (self._reading_paper_combo, "紙張色彩"),
            (self._link_hover_combo, "連結預覽"),
        ):
            widget.setAccessibleName(name)
            widget.setToolTip(name)
            if isinstance(widget, QComboBox):
                widget.setSizeAdjustPolicy(
                    QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
                widget.setMinimumContentsLength(10)
        self._set_reading_controls(preferences)
        self._reading_preset_combo.currentIndexChanged.connect(self._select_reading_preset)
        for combo in (self._reading_font_combo, self._reading_width_combo, self._reading_spacing_combo):
            combo.currentIndexChanged.connect(self._reading_detail_changed)
        for spin in (self._reading_font_size_spin, self._reading_width_spin,
                     self._reading_line_height_spin, self._reading_paragraph_spin,
                     self._reading_letter_spacing_spin):
            spin.valueChanged.connect(self._reading_detail_changed)
        self._reading_paper_combo.currentIndexChanged.connect(self._update_reading_preview)
        self._update_reading_preview()

        return page

    @staticmethod
    def _reading_control_row(combo, spin) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(combo, 1)
        layout.addWidget(spin)
        return row

    def _reading_preferences(self) -> ReadingPreferences:
        return normalize_reading_preferences(ReadingPreferences(
            preset=self._reading_preset_combo.currentData(),
            font=self._reading_font_combo.currentData(),
            font_size=self._reading_font_size_spin.value(),
            width=self._reading_width_combo.currentData(),
            spacing=self._reading_spacing_combo.currentData(),
            custom_width=self._reading_width_spin.value(),
            custom_line_height=self._reading_line_height_spin.value(),
            paragraph_spacing=self._reading_paragraph_spin.value(),
            paper=self._reading_paper_combo.currentData(),
            letter_spacing=self._reading_letter_spacing_spin.value(),
        ))

    def _set_reading_controls(self, preferences: ReadingPreferences):
        self._updating_reading = True
        try:
            for combo, value in (
                (self._reading_preset_combo, preferences.preset),
                (self._reading_font_combo, preferences.font),
                (self._reading_width_combo, preferences.width),
                (self._reading_spacing_combo, preferences.spacing),
                (self._reading_paper_combo, preferences.paper),
            ):
                combo.setCurrentIndex(combo.findData(value))
            self._reading_font_size_spin.setValue(preferences.font_size)
            self._reading_width_spin.setValue(preferences.custom_width)
            self._reading_line_height_spin.setValue(preferences.custom_line_height)
            self._reading_paragraph_spin.setValue(preferences.paragraph_spacing)
            self._reading_letter_spacing_spin.setValue(preferences.letter_spacing)
        finally:
            self._updating_reading = False

    def _select_reading_preset(self):
        if self._updating_reading:
            return
        name = self._reading_preset_combo.currentData()
        if name != "custom":
            self._set_reading_controls(preset_preferences(
                name,
                paper=self._reading_paper_combo.currentData(),
                letter_spacing=self._reading_letter_spacing_spin.value(),
            ))
        self._update_reading_preview()

    def _reset_letter_spacing(self):
        self._reading_letter_spacing_spin.setValue(LETTER_SPACING_DEFAULT)
        self._update_reading_preview()

    def _reading_detail_changed(self):
        if self._updating_reading:
            return
        self._reading_preset_combo.setCurrentIndex(self._reading_preset_combo.findData("custom"))
        self._update_reading_preview()

    def _update_reading_preview(self):
        if self._updating_reading or not hasattr(self, "_reading_sample"):
            return
        from .theme import get_theme

        preferences = self._reading_preferences()
        self._reading_width_spin.setEnabled(preferences.width == "custom")
        self._reading_line_height_spin.setEnabled(preferences.spacing == "custom")
        theme = get_theme(self._theme_combo.currentData())
        palettes = PAPER_PALETTES.get(preferences.paper)
        if palettes:
            light, dark = palettes
            palette = dark if theme.name == "dark" or preferences.paper == "low_contrast_dark" else light
            background, foreground = palette["page-bg"], palette["text"]
            border = palette["border"]
        else:
            background, foreground, border = theme.window, theme.text, theme.border
        self._reading_sample.setStyleSheet(
            f"QLabel#readingSample {{ background: {background}; color: {foreground}; "
            f"border: 1px solid {border}; border-radius: 8px; "
            f"font-family: {FONTS[preferences.font]}; font-size: {preferences.font_size}px; "
            f"letter-spacing: {preferences.letter_spacing:g}em; }}"
        )
        self._reading_sample.setText(
            "<b>留一點空間，讓思緒慢慢展開。</b><br>"
            "舒適的閱讀，從清楚的文字與適當的留白開始。<br>"
            "Read, reflect, and write your next idea."
        )

    def _build_export_tab(self, settings: QSettings) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(16, 16, 16, 16)

        last_size = settings.value("pdf_page_size", "A4") or "A4"
        last_orient = settings.value("pdf_orientation", "portrait") or "portrait"

        self._pdf_size_combo = QComboBox()
        for key, label in _PDF_SIZE_CHOICES:
            self._pdf_size_combo.addItem(label, key)
        size_idx = next(
            (i for i, (k, _) in enumerate(_PDF_SIZE_CHOICES) if k == last_size),
            0,
        )
        self._pdf_size_combo.setCurrentIndex(size_idx)
        form.addRow("PDF 紙張大小", self._pdf_size_combo)

        self._pdf_orient_combo = QComboBox()
        for key, label in _ORIENT_CHOICES:
            self._pdf_orient_combo.addItem(label, key)
        self._pdf_orient_combo.setCurrentIndex(
            1 if last_orient == "landscape" else 0,
        )

        def _sync_orientation():
            self._pdf_orient_combo.setEnabled(
                self._pdf_size_combo.currentData() != "single",
            )

        self._pdf_size_combo.currentIndexChanged.connect(_sync_orientation)
        _sync_orientation()
        form.addRow("PDF 方向", self._pdf_orient_combo)

        return page

    def _build_behavior_tab(self, settings: QSettings) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(16, 16, 16, 16)

        # Update check
        self._update_cb = QCheckBox("啟動時自動檢查更新（每日一次）")
        raw = settings.value("update_check_enabled", True)
        self._update_cb.setChecked(_bool_from_qsettings(raw))
        form.addRow("", self._update_cb)

        # Default for creation flows that do not ask explicitly.  The source
        # editor is the safe default; users can still choose Office from the
        # toolbar, Edit menu, shortcut, or new-note dialog.
        current_backend = normalize_backend(
            settings.value(EDIT_BACKEND_KEY, DEFAULT_BACKEND)
        )
        self._edit_backend_combo = QComboBox()
        self._edit_backend_combo.addItem(
            "原始 Markdown（純文字，建議）", SPLIT_BACKEND
        )
        self._edit_backend_combo.addItem(
            "Office 視覺編輯器（WYSIWYG）", WYSIWYG_BACKEND
        )
        self._edit_backend_combo.setCurrentIndex(
            1 if current_backend == WYSIWYG_BACKEND else 0
        )
        form.addRow("新筆記預設編輯器", self._edit_backend_combo)
        backend_hint = QLabel(
            "兩種方式都讀寫標準 .md 純文字；原始 Markdown 直接編輯文字、不經"
            "視覺轉換。Office 視覺編輯可能整理排版，遇到 wiki-links、callouts"
            " 或 front matter 時會先警告。純文字（.txt）一律使用原始編輯器。"
        )
        backend_hint.setWordWrap(True)
        form.addRow("", backend_hint)

        # v2: what a PREVIEW double-click does (VSCode Office Viewer style).
        current_dblclick = normalize_preview_double_click(
            settings.value(PREVIEW_DOUBLE_CLICK_KEY, PREVIEW_DOUBLE_CLICK_DEFAULT)
        )
        self._preview_dblclick_combo = QComboBox()
        self._preview_dblclick_combo.addItem(
            "維持原本行為（雙擊僅選取文字）", PREVIEW_DOUBLE_CLICK_INLINE
        )
        self._preview_dblclick_combo.addItem(
            "直接進入 Office 視覺編輯器", PREVIEW_DOUBLE_CLICK_WYSIWYG
        )
        self._preview_dblclick_combo.setCurrentIndex(
            1 if current_dblclick == PREVIEW_DOUBLE_CLICK_WYSIWYG else 0
        )
        form.addRow("檢視模式雙擊文件", self._preview_dblclick_combo)
        dblclick_hint = QLabel(
            "三擊仍可就地編輯單一區塊；此處只決定「雙擊」的行為；"
            "僅 Markdown 檔生效，.txt 與 PDF 不受影響。"
        )
        dblclick_hint.setWordWrap(True)
        form.addRow("", dblclick_hint)

        # Custom CSS
        css_path = settings.value("custom_css_path", "") or ""
        self._css_edit = QLineEdit(css_path)
        self._css_edit.setPlaceholderText("選用的 .css 檔案路徑")
        browse_btn = QPushButton("瀏覽…")
        css_row = QWidget()
        css_layout = QHBoxLayout(css_row)
        css_layout.setContentsMargins(0, 0, 0, 0)
        css_layout.addWidget(self._css_edit, 1)
        css_layout.addWidget(browse_btn)

        def _browse():
            path, _ = QFileDialog.getOpenFileName(
                self, "選擇 CSS 檔案", "", "CSS 樣式表 (*.css)",
            )
            if path:
                self._css_edit.setText(path)

        browse_btn.clicked.connect(_browse)
        form.addRow("自訂 CSS", css_row)

        try:
            libraries = DocumentLibraryStore().load()
        except OSError:
            libraries = []
        default_daily = default_subfolder(libraries, "Daily Notes")
        default_templates = default_subfolder(libraries, "Templates")

        daily_group = QGroupBox("Daily notes")
        daily_form = QFormLayout(daily_group)
        daily_path = settings.value(
            "daily_notes_folder", str(default_daily or "")
        ) or str(default_daily or "")
        self._daily_notes_edit = QLineEdit(str(daily_path))
        daily_browse = QPushButton("瀏覽…")
        daily_row = QWidget()
        daily_layout = QHBoxLayout(daily_row)
        daily_layout.setContentsMargins(0, 0, 0, 0)
        daily_layout.addWidget(self._daily_notes_edit, 1)
        daily_layout.addWidget(daily_browse)

        def _browse_daily_folder():
            path = QFileDialog.getExistingDirectory(
                self,
                "選擇 Daily notes 資料夾",
                self._daily_notes_edit.text(),
            )
            if path:
                self._daily_notes_edit.setText(path)

        daily_browse.clicked.connect(_browse_daily_folder)
        daily_form.addRow("資料夾", daily_row)
        daily_form.addRow("檔名格式", QLabel("YYYY-MM-DD（固定）"))

        self._daily_template_edit = QLineEdit(
            str(settings.value("daily_note_template", "") or "")
        )
        self._daily_template_edit.setPlaceholderText("選用的 Markdown 範本檔")
        daily_template_browse = QPushButton("瀏覽…")
        daily_template_row = QWidget()
        daily_template_layout = QHBoxLayout(daily_template_row)
        daily_template_layout.setContentsMargins(0, 0, 0, 0)
        daily_template_layout.addWidget(self._daily_template_edit, 1)
        daily_template_layout.addWidget(daily_template_browse)

        def _browse_daily_template():
            initial = self._daily_template_edit.text() or str(
                default_templates or ""
            )
            path, _ = QFileDialog.getOpenFileName(
                self,
                "選擇 Daily note 範本",
                initial,
                "Markdown 範本 (*.md)",
            )
            if path:
                self._daily_template_edit.setText(path)

        daily_template_browse.clicked.connect(_browse_daily_template)
        daily_form.addRow("範本檔", daily_template_row)
        form.addRow(daily_group)

        templates_group = QGroupBox("筆記範本")
        templates_form = QFormLayout(templates_group)
        templates_path = settings.value(
            "templates_folder", str(default_templates or "")
        ) or str(default_templates or "")
        self._templates_folder_edit = QLineEdit(str(templates_path))
        templates_browse = QPushButton("瀏覽…")
        templates_row = QWidget()
        templates_layout = QHBoxLayout(templates_row)
        templates_layout.setContentsMargins(0, 0, 0, 0)
        templates_layout.addWidget(self._templates_folder_edit, 1)
        templates_layout.addWidget(templates_browse)

        def _browse_templates_folder():
            path = QFileDialog.getExistingDirectory(
                self,
                "選擇筆記範本資料夾",
                self._templates_folder_edit.text(),
            )
            if path:
                self._templates_folder_edit.setText(path)

        templates_browse.clicked.connect(_browse_templates_folder)
        templates_form.addRow("資料夾", templates_row)
        form.addRow(templates_group)

        excluded_group = QGroupBox("排除資料夾")
        excluded_layout = QVBoxLayout(excluded_group)
        excluded_help = QLabel(
            "每行一項；可填資料夾名稱（任何層級）或相對路徑（例如 app_flutter/ios）。\n"
            "內建已排除 .git、node_modules 等常見版本控制與生成物資料夾。"
        )
        excluded_help.setWordWrap(True)
        excluded_layout.addWidget(excluded_help)
        self._excluded_folders_edit = QTextEdit()
        self._excluded_folders_edit.setAcceptRichText(False)
        raw_excluded = settings.value(EXCLUDED_FOLDERS_KEY, "") or ""
        if isinstance(raw_excluded, (list, tuple)):
            raw_excluded = "\n".join(str(value) for value in raw_excluded)
        self._excluded_folders_edit.setPlainText(str(raw_excluded))
        self._excluded_folders_edit.setPlaceholderText("ios\napp_flutter/generated")
        self._excluded_folders_edit.setFixedHeight(100)
        excluded_layout.addWidget(self._excluded_folders_edit)
        form.addRow(excluded_group)

        tangram_base = str(
            settings.value(TANGRAM_BASE_URL_KEY, DEFAULT_TANGRAM_BASE_URL) or ""
        )
        self._tangram_base_url_edit = QLineEdit(tangram_base)
        self._tangram_base_url_edit.setPlaceholderText(
            "https://tangram.tms-lab.online"
        )
        self._tangram_base_url_edit.setAccessibleName("Tangram 基底網址")
        form.addRow("Tangram 基底網址", self._tangram_base_url_edit)
        tangram_hint = QLabel(
            "空白表示尚未設定。只接受 http 或 https，"
            "例如 https://tangram.tms-lab.online。"
            "文件可用 front matter 的 tangram_url 或 tangram_id 連回 Tangram。"
        )
        tangram_hint.setWordWrap(True)
        form.addRow("", tangram_hint)

        return page

    def _build_translate_tab(self, settings: QSettings) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(16, 16, 16, 16)

        current_provider = normalize_provider(settings.value(PROVIDER_KEY))
        self._translate_provider_combo = QComboBox()
        for info in PROVIDERS:
            self._translate_provider_combo.addItem(info.label, info.key)
        provider_idx = next(
            (
                i
                for i, info in enumerate(PROVIDERS)
                if info.key == current_provider
            ),
            0,
        )
        self._translate_provider_combo.setCurrentIndex(provider_idx)
        form.addRow("翻譯服務", self._translate_provider_combo)

        note = QLabel()
        note.setWordWrap(True)
        form.addRow("", note)

        current_target = normalize_target(settings.value(TARGET_KEY))
        self._translate_target_combo = QComboBox()
        for code, label in TARGETS:
            self._translate_target_combo.addItem(label, code)
        target_idx = next(
            (i for i, (code, _) in enumerate(TARGETS) if code == current_target),
            0,
        )
        self._translate_target_combo.setCurrentIndex(target_idx)
        form.addRow("翻譯成", self._translate_target_combo)

        raw_deepl = str(settings.value(DEEPL_KEY, "") or "")
        loaded_deepl = load_deepl_key(settings)
        self._initial_deepl_key = loaded_deepl
        # Keep an unreadable DPAPI blob if the user opens Preferences and
        # clicks OK without typing a replacement key.
        self._deepl_key_unreadable = bool(
            raw_deepl.startswith(STORAGE_PREFIX) and not loaded_deepl
        )
        self._deepl_key_edit = QLineEdit(loaded_deepl)
        self._deepl_key_edit.setPlaceholderText("僅 DeepL 需要，例如 xxxxxxxx:fx")
        self._deepl_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        key_label = QLabel("DeepL 金鑰")
        form.addRow(key_label, self._deepl_key_edit)

        def _sync_provider():
            info = provider_info(self._translate_provider_combo.currentData())
            note.setText(info.note)
            # The key row stays visible but inert so the layout does not jump.
            key_label.setEnabled(info.needs_api_key)
            self._deepl_key_edit.setEnabled(info.needs_api_key)

        self._translate_provider_combo.currentIndexChanged.connect(_sync_provider)
        _sync_provider()

        hint = QLabel(
            "在預覽、PDF 或編輯器中選取文字後按右鍵，選擇「翻譯選取內容」。\n"
            "單次翻譯上限 3000 字元；免費服務有每日額度，請避免整章翻譯。"
        )
        hint.setWordWrap(True)
        form.addRow("", hint)

        return page

    def _build_about_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        title = QLabel(f"<h2>Markdown Viewer</h2>")
        title.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(title)

        ver = QLabel(t("settings.about.version", version=VERSION))
        layout.addWidget(ver)

        desc = QLabel("Markdown 筆記閱讀 / 編輯與 PDF 閱讀工具。")
        desc.setWordWrap(True)
        layout.addWidget(desc)

        layout.addStretch()
        return page

    # ── accept override ─────────────────────────────────────────────────

    def accept(self):
        """Collect changed values, persist to QSettings, and close."""
        settings = QSettings(_ORG, _APP)

        tangram_base = normalize_tangram_base_url(self._tangram_base_url_edit.text())
        if tangram_base is None:
            QMessageBox.warning(
                self,
                "Tangram 基底網址無效",
                "Tangram 基底網址只接受 http 或 https，"
                "或留空表示尚未設定。",
            )
            return

        # Appearance
        theme = self._theme_combo.currentData()
        zoom = self._zoom_combo.currentData()
        self.results["theme"] = theme
        self.results["content_zoom"] = zoom
        settings.setValue("theme", theme)
        settings.setValue("content_zoom", zoom)
        ui_language = normalize_ui_language_setting(self._language_combo.currentData())
        self.results[UI_LANGUAGE_KEY] = ui_language
        settings.setValue(UI_LANGUAGE_KEY, ui_language)
        for key, value in self._reading_preferences().to_settings().items():
            settings.setValue(key, value)
            self.results[key] = value
        hover_mode = save_hover_mode(self._link_hover_combo.currentData(), settings)
        self.results[HOVER_MODE_KEY] = hover_mode

        # Export
        pdf_size = self._pdf_size_combo.currentData()
        pdf_orient = self._pdf_orient_combo.currentData()
        self.results["pdf_page_size"] = pdf_size
        self.results["pdf_orientation"] = pdf_orient
        settings.setValue("pdf_page_size", pdf_size)
        settings.setValue("pdf_orientation", pdf_orient)

        # Behavior
        update_check = self._update_cb.isChecked()
        edit_backend_default = self._edit_backend_combo.currentData()
        self.results[EDIT_BACKEND_KEY] = edit_backend_default
        settings.setValue(EDIT_BACKEND_KEY, edit_backend_default)
        preview_dblclick = self._preview_dblclick_combo.currentData()
        self.results[PREVIEW_DOUBLE_CLICK_KEY] = preview_dblclick
        settings.setValue(PREVIEW_DOUBLE_CLICK_KEY, preview_dblclick)
        css_path = self._css_edit.text().strip()
        daily_notes_folder = self._daily_notes_edit.text().strip()
        daily_note_template = self._daily_template_edit.text().strip()
        templates_folder = self._templates_folder_edit.text().strip()
        excluded_folders = "\n".join(
            line.strip()
            for line in self._excluded_folders_edit.toPlainText().splitlines()
            if line.strip()
        )
        self.results["update_check_enabled"] = update_check
        self.results["custom_css_path"] = css_path
        self.results["daily_notes_folder"] = daily_notes_folder
        self.results["daily_note_template"] = daily_note_template
        self.results["templates_folder"] = templates_folder
        self.results[EXCLUDED_FOLDERS_KEY] = excluded_folders
        settings.setValue("update_check_enabled", update_check)
        settings.setValue("custom_css_path", css_path)
        settings.setValue("daily_notes_folder", daily_notes_folder)
        settings.setValue("daily_note_template", daily_note_template)
        settings.setValue("templates_folder", templates_folder)
        settings.setValue(EXCLUDED_FOLDERS_KEY, excluded_folders)
        self.results[TANGRAM_BASE_URL_KEY] = tangram_base
        settings.setValue(TANGRAM_BASE_URL_KEY, tangram_base)

        # Translation
        provider = self._translate_provider_combo.currentData()
        target = self._translate_target_combo.currentData()
        deepl_key = self._deepl_key_edit.text().strip()
        self.results[PROVIDER_KEY] = provider
        self.results[TARGET_KEY] = target
        self.results["translate_deepl_key_changed"] = (
            deepl_key != self._initial_deepl_key
        )
        settings.setValue(PROVIDER_KEY, provider)
        settings.setValue(TARGET_KEY, target)
        if not (
            self._deepl_key_unreadable
            and not deepl_key
            and deepl_key == self._initial_deepl_key
        ):
            save_deepl_key(settings, deepl_key)

        super().accept()
