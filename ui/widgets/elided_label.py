from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtWidgets import QLabel, QApplication

from ..i18n import tr
from ..toast_widget import ToastManager


class ElidedLabel(QLabel):
    """A single-line label that copies the full text when clicked."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full_text = text
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        super().setText(text)

    def setText(self, text: str):
        self._full_text = text
        super().setText(text)
        QTimer.singleShot(0, self._update_elide)

    def text(self) -> str:
        return self._full_text

    def setStyleSheet(self, style: str):
        super().setStyleSheet(style)
        QTimer.singleShot(0, self._update_elide)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_elide()

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(10, self._update_elide)

    def _update_elide(self):
        if not self._full_text:
            self.setToolTip("")
            return

        fm = QFontMetrics(self.font())
        available_width = self.width()

        if available_width <= 0:
            return

        elided = fm.horizontalAdvance(self._full_text) > available_width
        visible_text = (fm.elidedText(self._full_text, Qt.TextElideMode.ElideRight, available_width)
                        if elided else self._full_text)
        super().setText(visible_text)
        self.setToolTip(self._full_text if elided or len(self._full_text) > 50 else "")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._copy_to_clipboard()
        super().mousePressEvent(event)

    def _copy_to_clipboard(self):
        if not self._full_text:
            return

        clipboard = QApplication.clipboard()
        clipboard.setText(self._full_text)

        global_pos = self.mapToGlobal(self.rect().center())
        ToastManager.show_at_click(tr("copied_to_clipboard").format(self._full_text), global_pos, duration=2000)
