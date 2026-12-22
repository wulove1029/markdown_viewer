"""Virtualized PDF page thumbnail sidebar.

Only visible rows are painted or requested, so a 3,000-page document does not
create 3,000 widgets or keep every thumbnail in memory.
"""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QAbstractScrollArea

from .theme import LIGHT, Theme

SIDEBAR_WIDTH = 132
ROW_HEIGHT = 148
THUMB_WIDTH = 96
_CACHE_BUDGET = 8 * 1024 * 1024


def visible_thumbnail_indexes(
    scroll_y: int,
    viewport_height: int,
    page_count: int,
    row_height: int = ROW_HEIGHT,
    *,
    buffer: int = 2,
) -> list[int]:
    """Page indexes whose rows intersect the sidebar viewport, plus a small buffer."""
    if page_count <= 0 or row_height <= 0:
        return []
    first = max(0, int(scroll_y) // row_height - buffer)
    last = min(
        page_count - 1,
        (int(scroll_y) + max(1, int(viewport_height))) // row_height + buffer,
    )
    if last < first:
        return []
    return list(range(first, last + 1))


class PdfThumbnailSidebar(QAbstractScrollArea):
    page_activated = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("pdfThumbnailSidebar")
        self.setFixedWidth(SIDEBAR_WIDTH)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._page_count = 0
        self._current = 0
        self._theme: Theme = LIGHT
        self._pixmaps: dict[int, QPixmap] = {}
        self._bytes = 0
        self._order: list[int] = []
        self.verticalScrollBar().setSingleStep(ROW_HEIGHT // 2)
        self.setAccessibleName("PDF 頁面縮圖")
        self.viewport().setAccessibleName("PDF 頁面縮圖清單")

    def preferred_width(self) -> int:
        return SIDEBAR_WIDTH

    def set_page_count(self, count: int) -> None:
        self._page_count = max(0, int(count))
        self._pixmaps.clear()
        self._bytes = 0
        self._order.clear()
        self._update_range()
        self.viewport().update()

    def set_current_page(self, page: int) -> None:
        page = max(0, min(int(page), max(0, self._page_count - 1)))
        if page == self._current and self._page_count:
            self._ensure_visible(page)
            return
        self._current = page
        self._ensure_visible(page)
        self.viewport().update()

    def current_page(self) -> int:
        return self._current

    def page_count(self) -> int:
        return self._page_count

    def visible_pages(self) -> list[int]:
        return visible_thumbnail_indexes(
            self.verticalScrollBar().value(),
            self.viewport().height(),
            self._page_count,
        )

    def pixmap_for(self, page: int) -> QPixmap | None:
        return self._pixmaps.get(page)

    def store_pixmap(self, page: int, pixmap: QPixmap) -> None:
        if pixmap.isNull() or not (0 <= page < self._page_count):
            return
        cost = max(1, pixmap.width() * pixmap.height() * 4)
        previous = self._pixmaps.pop(page, None)
        if previous is not None and page in self._order:
            self._bytes -= max(1, previous.width() * previous.height() * 4)
            self._order.remove(page)
        self._pixmaps[page] = pixmap
        self._order.append(page)
        self._bytes += cost
        visible = set(self.visible_pages())
        while self._bytes > _CACHE_BUDGET and self._order:
            victim = self._order[0]
            if victim in visible and len(self._order) > 1:
                self._order.append(self._order.pop(0))
                if all(item in visible for item in self._order):
                    break
                continue
            self._order.pop(0)
            old = self._pixmaps.pop(victim, None)
            if old is not None:
                self._bytes -= max(1, old.width() * old.height() * 4)
        self.viewport().update()

    def apply_theme(self, theme: Theme) -> None:
        self._theme = theme
        self.viewport().update()

    def page_at(self, y: int) -> int | None:
        if self._page_count <= 0:
            return None
        page = (int(y) + self.verticalScrollBar().value()) // ROW_HEIGHT
        if 0 <= page < self._page_count:
            return page
        return None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_range()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            page = self.page_at(int(event.position().y()))
            if page is not None:
                self.page_activated.emit(page)
                event.accept()
                return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self.viewport())
        painter.fillRect(self.viewport().rect(), QColor(self._theme.surface))
        scroll = self.verticalScrollBar().value()
        for page in self.visible_pages():
            top = page * ROW_HEIGHT - scroll
            row = QRect(0, top, self.viewport().width(), ROW_HEIGHT)
            if page == self._current:
                painter.fillRect(row.adjusted(4, 4, -4, -4), QColor(self._theme.accent_soft))
            pixmap = self._pixmaps.get(page)
            thumb_h = ROW_HEIGHT - 36
            thumb_w = THUMB_WIDTH
            left = (self.viewport().width() - thumb_w) // 2
            frame = QRect(left, top + 8, thumb_w, thumb_h)
            painter.fillRect(frame, QColor("#ffffff"))
            if pixmap is not None and not pixmap.isNull():
                scaled = pixmap.scaled(
                    frame.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                painter.drawPixmap(
                    frame.x() + (frame.width() - scaled.width()) // 2,
                    frame.y() + (frame.height() - scaled.height()) // 2,
                    scaled,
                )
            painter.setPen(QColor(self._theme.border))
            painter.drawRect(frame.adjusted(0, 0, -1, -1))
            painter.setPen(QColor(self._theme.text))
            painter.drawText(
                QRect(0, top + ROW_HEIGHT - 24, self.viewport().width(), 20),
                Qt.AlignmentFlag.AlignCenter,
                str(page + 1),
            )
        painter.end()

    def _update_range(self) -> None:
        content = max(0, self._page_count * ROW_HEIGHT)
        self.verticalScrollBar().setRange(
            0, max(0, content - self.viewport().height())
        )
        self.verticalScrollBar().setPageStep(max(1, self.viewport().height()))

    def _ensure_visible(self, page: int) -> None:
        top = page * ROW_HEIGHT
        bottom = top + ROW_HEIGHT
        scroll = self.verticalScrollBar().value()
        height = self.viewport().height()
        if top < scroll:
            self.verticalScrollBar().setValue(top)
        elif bottom > scroll + height:
            self.verticalScrollBar().setValue(max(0, bottom - height))
