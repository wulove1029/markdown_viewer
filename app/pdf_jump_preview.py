"""Floating, non-destructive preview for a resolved PDF reference."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from .theme import LIGHT, Theme, menu_stylesheet


class PdfJumpPreview(QFrame):
    jump_requested = Signal()
    dismissed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("pdfJumpPreview")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._theme: Theme = LIGHT
        self._title = QLabel(self)
        self._title.setWordWrap(True)
        self._image = QLabel(self)
        self._image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image.setMinimumSize(240, 80)
        self._jump = QPushButton("跳至此處", self)
        self._close = QPushButton("關閉", self)
        self._jump.setAccessibleName("跳至參照目標")
        self._close.setAccessibleName("關閉參照預覽")
        self._jump.clicked.connect(self.jump_requested.emit)
        self._close.clicked.connect(self.dismiss)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self._jump)
        buttons.addWidget(self._close)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self._title)
        layout.addWidget(self._image)
        layout.addLayout(buttons)
        self.setAccessibleName("PDF 參照預覽")
        self.hide()
        self.apply_theme(self._theme)

    def apply_theme(self, theme: Theme) -> None:
        self._theme = theme
        self.setStyleSheet(
            menu_stylesheet(theme)
            + f"QFrame#pdfJumpPreview {{ background: {theme.surface};"
            f" border: 1px solid {theme.border}; }}"
            f"QLabel {{ color: {theme.text}; }}"
        )

    def show_target(self, title: str, pixmap: QPixmap | None, message: str = "") -> None:
        self._title.setText(title)
        if pixmap is not None and not pixmap.isNull():
            self._image.setPixmap(pixmap)
            self._image.setText("")
        else:
            self._image.setPixmap(QPixmap())
            self._image.setText(message or "無法產生預覽")
        self.adjustSize()
        self.show()
        self.raise_()
        self.setFocus()

    def dismiss(self) -> None:
        if not self.isVisible():
            return
        self.hide()
        self.dismissed.emit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.jump_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)
