"""Table-of-contents panel for Markdown headings and PDF outlines."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .theme import LIGHT, Theme

_TARGET_ROLE = Qt.ItemDataRole.UserRole
_LEVEL_ROLE = Qt.ItemDataRole.UserRole.value + 1
_DEPTH_ROLE = Qt.ItemDataRole.UserRole.value + 2
_HAS_CHILDREN_ROLE = Qt.ItemDataRole.UserRole.value + 3
_COLLAPSED_ROLE = Qt.ItemDataRole.UserRole.value + 4

_TOC_INDENT = 14
_TOC_LEFT_PADDING = 10
_TOC_RIGHT_PADDING = 10
_TOC_CHEVRON_SLOT = 16
_TOC_ROW_HEIGHT = 30
_MAX_TOC_DEPTH = 5


def has_children(levels: list[int], index: int) -> bool:
    """True when the next heading is nested under *index*."""
    if index < 0 or index + 1 >= len(levels):
        return False
    return levels[index + 1] > levels[index]


def visible_entry_indexes(
    levels: list[int],
    titles: list[str],
    query: str,
    collapsed: set[int],
) -> list[int]:
    """Indexes to show.

    A blank query hides descendants of collapsed headings. A keyword query
    ignores collapse and keeps every match plus its ancestor headings, in
    document order, so the surrounding hierarchy stays readable.
    """
    count = len(levels)
    terms = query.casefold().split()
    if terms:
        folded = [title.casefold() for title in titles]
        keep: set[int] = set()
        for index, title in enumerate(folded):
            if not all(term in title for term in terms):
                continue
            keep.add(index)
            level = levels[index]
            for previous in range(index - 1, -1, -1):
                if levels[previous] < level:
                    keep.add(previous)
                    level = levels[previous]
        return [index for index in range(count) if index in keep]

    hidden: set[int] = set()
    stack: list[int] = []
    for index, level in enumerate(levels):
        while stack and stack[-1] >= level:
            stack.pop()
        if stack:
            hidden.add(index)
        if index in collapsed and has_children(levels, index):
            stack.append(level)
    return [index for index in range(count) if index not in hidden]


def _normalise_level(level) -> int:
    try:
        return max(1, int(level))
    except (TypeError, ValueError):
        return 1


def _visual_depth(level) -> int:
    return min(_MAX_TOC_DEPTH, _normalise_level(level) - 1)


class _TocDelegate(QStyledItemDelegate):
    """Paint compact heading rows with real indentation and hierarchy guides."""

    def __init__(self, theme: Theme = LIGHT, parent=None):
        super().__init__(parent)
        self._theme = theme
        self._guide_color = QColor(theme.border)
        self._guide_color.setAlpha(170)

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        self._guide_color = QColor(theme.border)
        self._guide_color.setAlpha(170)
        if self.parent() is not None and hasattr(self.parent(), "viewport"):
            self.parent().viewport().update()

    @staticmethod
    def _depth(index) -> int:
        value = index.data(_DEPTH_ROLE)
        try:
            return min(_MAX_TOC_DEPTH, max(0, int(value)))
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _font_for(base_font: QFont, depth: int, enabled: bool = True) -> QFont:
        font = QFont(base_font)
        if not enabled:
            font.setWeight(QFont.Weight.Normal)
            return font
        if depth == 0:
            font.setWeight(QFont.Weight.DemiBold)
            point_size = font.pointSize()
            if point_size > 0:
                font.setPointSize(point_size + 1)
            elif font.pixelSize() > 0:
                font.setPixelSize(font.pixelSize() + 1)
        elif depth == 1:
            font.setWeight(QFont.Weight.Medium)
        else:
            font.setWeight(QFont.Weight.Normal)
        return font

    @staticmethod
    def text_rect(
        rect: QRect | QRectF,
        depth: int,
        direction: Qt.LayoutDirection = Qt.LayoutDirection.LeftToRight,
    ) -> QRectF:
        """Available title geometry; exposed to keep indentation testable."""
        rect = QRectF(rect)
        depth = min(_MAX_TOC_DEPTH, max(0, int(depth)))
        indent = _TOC_LEFT_PADDING + _TOC_CHEVRON_SLOT + depth * _TOC_INDENT
        if direction == Qt.LayoutDirection.RightToLeft:
            return QRectF(
                rect.left() + _TOC_RIGHT_PADDING,
                rect.top(),
                max(0.0, rect.width() - indent - _TOC_RIGHT_PADDING),
                rect.height(),
            )
        return QRectF(
            rect.left() + indent,
            rect.top(),
            max(0.0, rect.width() - indent - _TOC_RIGHT_PADDING),
            rect.height(),
        )

    def sizeHint(self, option, index):  # noqa: N802 (Qt override)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        enabled = bool(index.flags() & Qt.ItemFlag.ItemIsEnabled)
        font = self._font_for(opt.font, self._depth(index), enabled)
        base = super().sizeHint(opt, index)
        return QSize(
            base.width(),
            max(_TOC_ROW_HEIGHT, QFontMetrics(font).height() + 8),
        )

    def paint(self, painter, option, index):  # noqa: N802 (Qt override)
        style = option.widget.style() if option.widget else QApplication.style()
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        title = opt.text
        depth = self._depth(index)
        enabled = bool(option.state & QStyle.StateFlag.State_Enabled)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        direction = (
            option.widget.layoutDirection()
            if option.widget is not None
            else Qt.LayoutDirection.LeftToRight
        )

        # Let the active QSS draw one continuous hover/selection surface, then
        # add hierarchy and text ourselves.
        opt.text = ""
        opt.icon = QIcon()
        opt.features &= ~QStyleOptionViewItem.ViewItemFeature.HasDecoration
        style.drawControl(
            QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget
        )

        rect = QRectF(option.rect)
        text_rect = self.text_rect(rect, depth, direction)
        right_to_left = direction == Qt.LayoutDirection.RightToLeft

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # A quiet vertical rail per ancestor makes heading depth visible.
        # Headings with children also get a chevron that collapses that branch.
        painter.setPen(QPen(self._guide_color, 1.0))
        for lane in range(depth):
            offset = _TOC_LEFT_PADDING + lane * _TOC_INDENT + _TOC_INDENT / 2
            x = rect.right() - offset if right_to_left else rect.left() + offset
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))

        if index.data(_HAS_CHILDREN_ROLE):
            self._paint_chevron(
                painter,
                self.chevron_rect(rect, depth, direction),
                bool(index.data(_COLLAPSED_ROLE)),
                right_to_left,
                QColor(self._theme.text_muted),
            )

        if selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(self._theme.accent))
            bar_x = rect.right() - 4 if right_to_left else rect.left() + 1
            painter.drawRoundedRect(
                QRectF(bar_x, rect.top() + 4, 3, max(0.0, rect.height() - 8)),
                1.5,
                1.5,
            )

        font = self._font_for(option.font, depth, enabled)
        metrics = QFontMetrics(font)
        elided = metrics.elidedText(
            title,
            Qt.TextElideMode.ElideRight,
            max(0, int(text_rect.width())),
        )
        if not enabled:
            text_color = self._theme.text_subtle
        elif selected or depth < 2:
            text_color = self._theme.text
        else:
            text_color = self._theme.text_muted
        painter.setFont(font)
        painter.setPen(QColor(text_color))
        alignment = Qt.AlignmentFlag.AlignVCenter | (
            Qt.AlignmentFlag.AlignRight
            if right_to_left
            else Qt.AlignmentFlag.AlignLeft
        )
        painter.drawText(text_rect, alignment, elided)
        painter.restore()

    def chevron_rect(
        self,
        rect: QRect | QRectF,
        depth: int,
        direction: Qt.LayoutDirection = Qt.LayoutDirection.LeftToRight,
    ) -> QRectF:
        """Click target for the collapse marker, just before the title."""
        text = self.text_rect(rect, depth, direction)
        size = 10.0
        top = QRectF(rect).center().y() - size / 2
        if direction == Qt.LayoutDirection.RightToLeft:
            left = text.right() + 3
        else:
            left = text.left() - size - 4
        return QRectF(left, top, size, size)

    @staticmethod
    def _paint_chevron(
        painter, rect: QRectF, collapsed: bool, right_to_left: bool, color: QColor
    ) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        center_x = rect.center().x()
        center_y = rect.center().y()
        if collapsed:
            if right_to_left:
                points = [
                    QPointF(center_x + 3, center_y),
                    QPointF(center_x - 3, center_y - 4),
                    QPointF(center_x - 3, center_y + 4),
                ]
            else:
                points = [
                    QPointF(center_x - 3, center_y - 4),
                    QPointF(center_x - 3, center_y + 4),
                    QPointF(center_x + 3, center_y),
                ]
        else:
            points = [
                QPointF(center_x - 4, center_y - 3),
                QPointF(center_x + 4, center_y - 3),
                QPointF(center_x, center_y + 3),
            ]
        painter.drawPolygon(QPolygonF(points))


class TocView(QWidget):
    entries_changed = Signal(object)

    def __init__(self, on_anchor_clicked, parent=None):
        super().__init__(parent)
        self._on_anchor_clicked = on_anchor_clicked
        self._anchors: list[str | int] = []
        self._entries: list = []
        self._collapsed: set[int] = set()
        self._theme = LIGHT

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(8, 8, 8, 0)
        toolbar.setSpacing(4)
        self._filter = QLineEdit()
        self._filter.setObjectName("tocFilter")
        self._filter.setPlaceholderText("篩選大綱…")
        self._filter.setClearButtonEnabled(True)
        self._filter.setAccessibleName("篩選大綱")
        # No key-stealing event filter: IME composition stays inside the field.
        self._filter.textChanged.connect(self._apply_visibility)
        self._expand_button = QToolButton()
        self._expand_button.setObjectName("tocExpandAll")
        self._expand_button.setText("全部展開")
        self._expand_button.setToolTip("全部展開")
        self._expand_button.clicked.connect(self.expand_all)
        self._collapse_button = QToolButton()
        self._collapse_button.setObjectName("tocCollapseAll")
        self._collapse_button.setText("全部摺疊")
        self._collapse_button.setToolTip("全部摺疊")
        self._collapse_button.clicked.connect(self.collapse_all)
        toolbar.addWidget(self._filter, 1)
        toolbar.addWidget(self._expand_button)
        toolbar.addWidget(self._collapse_button)
        layout.addLayout(toolbar)

        self._filter_empty = QLabel("沒有符合的標題")
        self._filter_empty.setObjectName("tocFilterEmpty")
        self._filter_empty.hide()
        layout.addWidget(self._filter_empty)

        self._list = QListWidget()
        self._list.setObjectName("tocList")
        self._list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._list.setWordWrap(False)
        self._list.setSpacing(0)
        self._list.setMouseTracking(True)
        self._list.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        self._delegate = _TocDelegate(LIGHT, self._list)
        self._list.setItemDelegate(self._delegate)
        self._list.itemClicked.connect(self._on_item_clicked)
        self._list.viewport().installEventFilter(self)
        self._list.installEventFilter(self)
        layout.addWidget(self._list)

        self.apply_theme(LIGHT)
        self._apply_visibility()

    def apply_theme(self, theme: Theme):
        self._theme = theme
        self.setStyleSheet(f"background: {theme.surface};")
        self._delegate.set_theme(theme)
        self._list.setStyleSheet(self._list_stylesheet(theme))
        self._filter.setStyleSheet(
            f"QLineEdit {{ background: {theme.window}; color: {theme.text};"
            f" border: 1px solid {theme.border}; border-radius: 6px; padding: 4px 8px; }}"
            f"QLineEdit:focus {{ border-color: {theme.accent}; }}"
        )
        self._filter_empty.setStyleSheet(
            f"color: {theme.text_muted}; padding: 4px 10px; background: transparent;"
        )
        button_style = (
            f"QToolButton {{ color: {theme.text}; background: {theme.surface_alt};"
            f" border: 1px solid {theme.border}; border-radius: 6px; padding: 4px 8px; }}"
            f"QToolButton:hover {{ background: {theme.surface_hover}; }}"
            f"QToolButton:disabled {{ color: {theme.text_subtle}; }}"
        )
        self._expand_button.setStyleSheet(button_style)
        self._collapse_button.setStyleSheet(button_style)

    @staticmethod
    def _list_stylesheet(theme: Theme) -> str:
        return f"""
QListWidget#tocList {{
    background: {theme.surface};
    border: none;
    color: {theme.text};
    outline: 0;
}}
QListWidget#tocList:focus {{
    border: none;
}}
QListWidget#tocList::item {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 0;
}}
QListWidget#tocList::item:hover {{
    background: {theme.surface_hover};
}}
QListWidget#tocList::item:selected {{
    background: {theme.surface_active};
    border-color: {theme.accent_soft};
}}
QListWidget#tocList::item:selected:active {{
    border-color: {theme.accent};
}}
QListWidget#tocList::item:disabled {{
    background: transparent;
    color: {theme.text_subtle};
}}
"""

    def _populate(self, entries, empty_text: str) -> None:
        self._entries = list(entries)
        self._collapsed = set()
        self.entries_changed.emit(self._entries)
        self._list.clear()
        self._anchors = []
        self._empty_text = empty_text

        if not entries:
            item = QListWidgetItem(empty_text)
            item.setToolTip(empty_text)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self._list.addItem(item)
            self._apply_visibility()
            return

        levels = [_normalise_level(level) for level, _title, _target in self._entries]
        for index, (raw_level, raw_title, target) in enumerate(self._entries):
            level = levels[index]
            title = str(raw_title)
            item = QListWidgetItem(title)
            item.setToolTip(title)
            item.setData(_TARGET_ROLE, target)
            item.setData(_LEVEL_ROLE, level)
            item.setData(_DEPTH_ROLE, _visual_depth(level))
            item.setData(_HAS_CHILDREN_ROLE, has_children(levels, index))
            item.setData(_COLLAPSED_ROLE, False)
            self._list.addItem(item)
            self._anchors.append(target)
        self._apply_visibility()

    def _entry_levels(self) -> list[int]:
        return [_normalise_level(level) for level, _title, _target in self._entries]

    def _apply_visibility(self, *_args) -> None:
        entries = self._entries
        self._expand_button.setEnabled(bool(entries))
        self._collapse_button.setEnabled(bool(entries))
        if not entries:
            self._filter_empty.hide()
            return
        levels = self._entry_levels()
        titles = [str(title) for _level, title, _target in entries]
        visible = set(
            visible_entry_indexes(levels, titles, self._filter.text(), self._collapsed)
        )
        filtering = bool(self._filter.text().strip())
        for index in range(len(entries)):
            item = self._list.item(index)
            item.setHidden(index not in visible)
            nested = has_children(levels, index)
            item.setData(_HAS_CHILDREN_ROLE, nested)
            item.setData(
                _COLLAPSED_ROLE,
                nested and index in self._collapsed and not filtering,
            )
        self._filter_empty.setVisible(filtering and not visible)
        if self._list.viewport() is not None:
            self._list.viewport().update()

    def expand_all(self) -> None:
        self._collapsed.clear()
        self._apply_visibility()

    def collapse_all(self) -> None:
        levels = self._entry_levels()
        self._collapsed = {
            index for index in range(len(levels)) if has_children(levels, index)
        }
        self._apply_visibility()

    def toggle_collapsed(self, row: int) -> None:
        levels = self._entry_levels()
        if not has_children(levels, row):
            return
        if row in self._collapsed:
            self._collapsed.remove(row)
        else:
            self._collapsed.add(row)
        self._apply_visibility()

    def eventFilter(self, watched, event):  # noqa: N802
        if watched is self._list.viewport() and event.type() in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
        ):
            if event.button() == Qt.MouseButton.LeftButton:
                point = event.position()
                row = self._chevron_at(QPoint(int(point.x()), int(point.y())))
                if row is not None:
                    if event.type() == QEvent.Type.MouseButtonPress:
                        self.toggle_collapsed(row)
                    return True
        if watched is self._list and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Left:
                self._set_current_collapsed(True)
                return True
            if event.key() == Qt.Key.Key_Right:
                self._set_current_collapsed(False)
                return True
        return super().eventFilter(watched, event)

    def _chevron_at(self, pos: QPoint) -> int | None:
        item = self._list.itemAt(pos)
        if item is None or not item.data(_HAS_CHILDREN_ROLE):
            return None
        row = self._list.row(item)
        rect = QRectF(self._list.visualItemRect(item))
        depth = item.data(_DEPTH_ROLE) or 0
        chevron = self._delegate.chevron_rect(
            rect, int(depth), self._list.layoutDirection()
        )
        if chevron.contains(QPointF(pos)):
            return row
        return None

    def _set_current_collapsed(self, collapsed: bool) -> None:
        row = self._list.currentRow()
        levels = self._entry_levels()
        if not has_children(levels, row):
            return
        if collapsed:
            self._collapsed.add(row)
        else:
            self._collapsed.discard(row)
        self._apply_visibility()

    def update_headings(self, headings: list[tuple[int, str, str]]):
        """Populate Markdown headings as ``(level, text, anchor_id)``."""
        self._populate(headings, "目前文件沒有標題")

    def update_outline(self, entries: list[tuple[int, str, int]]):
        """Populate a PDF outline as ``(level, title, zero-based page)``."""
        normalised = [
            (level, title, int(page0)) for level, title, page0 in entries
        ]
        self._populate(normalised, "此 PDF 沒有大綱")

    def set_active_anchor(self, anchor: str | int | None):
        if anchor is None or anchor == "":
            self._list.clearSelection()
            self._list.setCurrentItem(None)
            return
        for i in range(self._list.count()):
            if self._list.item(i).data(_TARGET_ROLE) == anchor:
                self._list.blockSignals(True)
                self._list.setCurrentRow(i)
                self._list.blockSignals(False)
                if not self._list.item(i).isHidden():
                    self._list.scrollToItem(self._list.item(i))
                return
        self._list.clearSelection()
        self._list.setCurrentItem(None)

    def _on_item_clicked(self, item: QListWidgetItem):
        target = item.data(_TARGET_ROLE)
        if target is not None:
            self._on_anchor_clicked(target)

    def entries(self):
        return list(getattr(self, "_entries", []))

    def step(self, direction: int):
        if not self._anchors or not direction:
            return
        count = self._list.count()
        row = self._list.currentRow()
        nxt = row
        while True:
            nxt += direction
            if nxt < 0 or nxt >= count:
                return
            item = self._list.item(nxt)
            if item is None or item.isHidden():
                continue
            if not (item.flags() & Qt.ItemFlag.ItemIsEnabled):
                continue
            target = item.data(_TARGET_ROLE)
            if target is None:
                continue
            self._list.setCurrentRow(nxt)
            self._on_anchor_clicked(target)
            return
