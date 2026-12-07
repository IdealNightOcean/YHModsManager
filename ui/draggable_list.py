from collections.abc import Iterable, Sequence
from typing import Optional

from PyQt6.QtCore import (
    QByteArray, QDataStream, QIODevice, QItemSelection, QItemSelectionModel, QMimeData, QSignalBlocker,
    QTimer, Qt, pyqtSignal,
)
from PyQt6.QtGui import QDrag, QColor, QPainter, QPen, QBrush
from PyQt6.QtWidgets import QListWidget, QAbstractItemView, QListView

from yh_mods_manager_sdk import ListType, Mod
from .dependency_lines import DependencyLinesWidget
from .theme_manager import get_color
from .widgets.mod_list_item import ModListItem

TRANSFER_GROUP_ROLE = Qt.ItemDataRole.UserRole + 1


class DraggableListWidget(QListWidget):
    MOD_MIME_TYPE = "application/x-mod"
    mods_dropped = pyqtSignal(list, object)
    highlight_changed = pyqtSignal(str)
    clear_selection_requested = pyqtSignal()

    @classmethod
    def set_game_mime_type(cls, game_id: str):
        cls.MOD_MIME_TYPE = f"application/x-{game_id}-mod"

    def __init__(self, list_type: ListType = ListType.DISABLED, parent=None, *, transfer_only=False):
        super().__init__(parent)
        self.list_type = list_type
        self._transfer_only = transfer_only
        self._transfer_peer: Optional[DraggableListWidget] = None
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setAlternatingRowColors(True)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self._dependency_widget: Optional[DependencyLinesWidget] = None
        self._mod_rows: dict[str, tuple[int, ModListItem]] | None = None
        if not transfer_only:
            model = self.model()
            model.rowsInserted.connect(self._invalidate_mod_rows)
            model.rowsRemoved.connect(self._invalidate_mod_rows)
            model.rowsMoved.connect(self._invalidate_mod_rows)
            model.modelReset.connect(self._invalidate_mod_rows)
        self._drop_indicator_row: int = -1
        self._drag_position = None
        self._transfer_indicator_rows: list[int] = []
        self._is_dragging: bool = False
        self._auto_scroll_timer = QTimer(self)
        self._auto_scroll_timer.timeout.connect(self._do_auto_scroll)
        self._scroll_direction = 0
        self._scroll_speed = 0

    def _invalidate_mod_rows(self):
        self._mod_rows = None

    def mod_rows(self) -> dict[str, tuple[int, "ModListItem"]]:
        if self._mod_rows is None:
            self._mod_rows = {
                item.mod.id: (row, item) for row in range(self.count())
                if (item := self.item(row)) is not None
            }
        return self._mod_rows

    def find_mod_item(self, mod_id: str) -> Optional["ModListItem"]:
        row = self.mod_rows().get(mod_id)
        return row[1] if row is not None else None

    def set_mod_order(self, mods: Sequence[Mod]) -> dict[str, tuple[int, ModListItem]]:
        """Reuse list items by row and publish the new lookup after assigning their Mods."""
        old_count = self.count()
        model = self.model()
        if old_count > len(mods):
            model.removeRows(len(mods), old_count - len(mods))

        rows = {}
        first_changed, last_changed = old_count, -1
        for row, mod in enumerate(mods):
            if row < old_count:
                item = self.item(row)
                if item.mod is not mod:
                    item.mod = mod
                    first_changed = min(row, first_changed)
                    last_changed = row
            else:
                item = ModListItem(mod)
                self.addItem(item)
            rows[mod.id] = (row, item)
        self._mod_rows = rows
        if first_changed <= last_changed:
            model.dataChanged.emit(model.index(first_changed, 0), model.index(last_changed, 0), [])
        return rows

    def selected_items_in_order(self):
        return sorted((item for item in self.selectedItems() if not item.isHidden()), key=self.row)

    def replace_selected_rows(self, rows: Iterable[int], *, current_row: int | None = None):
        selection = QItemSelection()
        model = self.model()
        start = end = -1
        for row in rows:
            if end >= 0 and row != end + 1:
                selection.select(model.index(start, 0), model.index(end, 0))
                start = -1
            if start < 0:
                start = row
            end = row
        if start >= 0:
            selection.select(model.index(start, 0), model.index(end, 0))
        current = model.index(current_row if current_row is not None else end, 0)
        scroll_bar = self.verticalScrollBar()
        scroll_value = scroll_bar.value()
        with QSignalBlocker(self):
            selection_model = self.selectionModel()
            selection_model.select(selection, QItemSelectionModel.SelectionFlag.ClearAndSelect)
            selection_model.setCurrentIndex(current, QItemSelectionModel.SelectionFlag.NoUpdate)
        scroll_bar.setValue(scroll_value)

    def set_transfer_peer(self, peer: "DraggableListWidget"):
        self._transfer_peer = peer

    def _accepts_drag(self, event) -> bool:
        source = event.source()
        if not isinstance(source, DraggableListWidget) or not event.mimeData().hasFormat(self.MOD_MIME_TYPE):
            return False
        return source is self._transfer_peer if self._transfer_only else not source._transfer_only

    def set_dependency_widget(self, widget: DependencyLinesWidget):
        self._dependency_widget = widget
        widget.setGeometry(self.viewport().rect())

    def get_dependency_widget(self) -> Optional[DependencyLinesWidget]:
        return self._dependency_widget

    def set_highlight_mod(self, mod_id: Optional[str]):
        """设置悬停高亮的Mod（掠过）"""
        if self._dependency_widget:
            self._dependency_widget.set_highlight_mod(mod_id, is_selected=False)
        self.highlight_changed.emit(mod_id or "")

    def mousePressEvent(self, event):
        item = self.itemAt(event.pos())
        if not item:
            self.clear_selection_requested.emit()
            self.clearSelection()
        super().mousePressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._dependency_widget:
            self._dependency_widget.setGeometry(self.viewport().rect())

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        if self._transfer_indicator_rows:
            self.viewport().update()
        if self._drag_position is not None:
            self._update_drop_indicator()
        if self._dependency_widget:
            self._dependency_widget.setGeometry(self.viewport().rect())
            self._dependency_widget.update()

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        if self.list_type == ListType.ENABLED and self._dependency_widget:
            item = self.itemAt(event.pos())
            if item:
                self.set_highlight_mod(item.mod.id)
            else:
                self.set_highlight_mod(None)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if self.list_type == ListType.ENABLED and self._dependency_widget:
            self.set_highlight_mod(None)

    def startDrag(self, supported_actions):
        selected_items = self.selected_items_in_order()
        mod_ids = [item.data(Qt.ItemDataRole.UserRole) if self._transfer_only else item.mod.id
                   for item in selected_items if item.flags() & Qt.ItemFlag.ItemIsDragEnabled]
        if not mod_ids:
            return

        mime_data = QMimeData()
        data = QByteArray()
        stream = QDataStream(data, QIODevice.OpenModeFlag.WriteOnly)
        stream.writeInt32(len(mod_ids))
        for mod_id in mod_ids:
            stream.writeString(mod_id.encode('utf-8'))
        mime_data.setData(self.MOD_MIME_TYPE, data)

        drag = QDrag(self)
        drag.setMimeData(mime_data)

        drag.exec(Qt.DropAction.MoveAction)

    def _read_dragged_ids(self, event) -> list[str]:
        data = event.mimeData().data(self.MOD_MIME_TYPE)
        stream = QDataStream(data, QIODevice.OpenModeFlag.ReadOnly)
        count = stream.readInt32()
        if not 0 < count <= event.source().count():
            return []
        return [stream.readString().decode('utf-8') for _ in range(count)]

    def _show_transfer_indicators(self, event):
        source = event.source()
        ids = set(self._read_dragged_ids(event))
        groups = set()
        for row in range(source.count()):
            item = source.item(row)
            if item.data(Qt.ItemDataRole.UserRole) in ids:
                groups.add(item.data(TRANSFER_GROUP_ROLE))
        groups.discard(None)

        last_rows = {}
        for row in range(self.count()):
            group = self.item(row).data(TRANSFER_GROUP_ROLE)
            if group in groups:
                last_rows[group] = row
        self._transfer_indicator_rows = list(last_rows.values())

        if self._transfer_indicator_rows and not self._transfer_indicator_positions():
            first = self.item(self._transfer_indicator_rows[0])
            self.scrollToItem(first, QAbstractItemView.ScrollHint.PositionAtCenter)
        self.viewport().update()

    def _transfer_indicator_positions(self) -> list[int]:
        positions = []
        height = self.viewport().height()
        for row in self._transfer_indicator_rows:
            item = self.item(row)
            if item is not None:
                y = self.visualItemRect(item).bottom() + 1
                if 0 <= y <= height:
                    positions.append(min(y, height - 1))
        return positions

    def dragEnterEvent(self, event):
        if self._accepts_drag(event):
            event.acceptProposedAction()
            self._is_dragging = True
            if self._transfer_only:
                self._show_transfer_indicators(event)
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if not self._accepts_drag(event):
            if self._is_dragging:
                self._clear_drop_indicator()
            event.ignore()
            return

        event.acceptProposedAction()
        if self._transfer_only:
            if not self._is_dragging:
                self._is_dragging = True
                self._show_transfer_indicators(event)
            return

        pos = event.position().toPoint()
        self._drag_position = pos
        self._is_dragging = True
        self._update_drop_indicator()

        viewport_height = self.viewport().height()
        y = pos.y()
        scroll_margin = 30

        if y < scroll_margin:
            self._scroll_direction = -1
            self._scroll_speed = max(1, (scroll_margin - y) // 5)
            if not self._auto_scroll_timer.isActive():
                self._auto_scroll_timer.start(50)
        elif y > viewport_height - scroll_margin:
            self._scroll_direction = 1
            self._scroll_speed = max(1, (y - (viewport_height - scroll_margin)) // 5)
            if not self._auto_scroll_timer.isActive():
                self._auto_scroll_timer.start(50)
        else:
            self._stop_auto_scroll()

    def _do_auto_scroll(self):
        if self._scroll_direction == 0:
            return
        scrollbar = self.verticalScrollBar()
        new_value = scrollbar.value() + (self._scroll_direction * self._scroll_speed)
        new_value = max(scrollbar.minimum(), min(scrollbar.maximum(), new_value))
        scrollbar.setValue(new_value)

    def _stop_auto_scroll(self):
        self._auto_scroll_timer.stop()
        self._scroll_direction = 0
        self._scroll_speed = 0

    def _update_drop_indicator(self):
        index = self.indexAt(self._drag_position)
        self._drop_indicator_row = index.row() if index.isValid() else self.count()
        self.viewport().update()

    def _clear_drop_indicator(self):
        self._drag_position = None
        self._drop_indicator_row = -1
        self._transfer_indicator_rows.clear()
        self._is_dragging = False
        self._stop_auto_scroll()
        self.viewport().update()

    def dragLeaveEvent(self, event):
        self._clear_drop_indicator()
        super().dragLeaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)

        if not self._is_dragging:
            return

        if self._transfer_only:
            positions = self._transfer_indicator_positions()
        elif self._drop_indicator_row >= 0:
            item = self.item(self._drop_indicator_row)
            if item:
                y_pos = self.visualItemRect(item).top()
            else:
                last_item = self.item(self.count() - 1)
                y_pos = (self.visualItemRect(last_item).bottom() if last_item and not last_item.isHidden()
                         else self._drag_position.y() if last_item else 0)
            positions = [y_pos] if 0 <= y_pos <= self.viewport().height() else []
        else:
            return

        if not positions:
            return

        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = QColor(get_color('drop_indicator'))
        pen = QPen(color, 3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        left, right = 10, self.viewport().width() - 20
        painter.setBrush(QBrush(color))
        for y_pos in positions:
            painter.drawLine(left, y_pos, right, y_pos)
            painter.drawEllipse(left - 3, y_pos - 3, 6, 6)
            painter.drawEllipse(right - 3, y_pos - 3, 6, 6)
        painter.end()

    def dropEvent(self, event):
        self._clear_drop_indicator()

        if not self._accepts_drag(event):
            event.ignore()
            return
        mod_ids = self._read_dragged_ids(event)
        if not mod_ids:
            event.ignore()
            return
        target = None if self._transfer_only else self.itemAt(event.position().toPoint())
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        self.mods_dropped.emit(mod_ids, target.mod.id if target is not None else None)
