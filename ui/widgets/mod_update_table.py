"""
MOD更新表格组件
展示MOD更新信息的表格，支持排序和增量更新
"""

from collections.abc import Iterable
from datetime import datetime

from PyQt6.QtCore import QAbstractTableModel, QCollator, QEvent, QModelIndex, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QTableView, QWidget, QVBoxLayout,
    QLabel, QHeaderView, QAbstractItemView, QFrame, QMenu, QProgressBar, QStyle, QStyleOptionViewItem
)

from yh_mods_manager_sdk import Mod, ModType
from ui.i18n import tr
from ui.styles import get_calculated_font_size, FontSize
from yh_mods_manager_sdk.ui_enums import PropertyName
from ui.ui_enums import LabelType, FrameType, TableType, MenuType


_NAME, _LOCAL_UPDATE, _STEAM_UPDATE, _TYPE, _ENABLED = range(5)


class _UpdateModel(QAbstractTableModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.rows: list[Mod] = []
        self.positions: dict[str, int] = {}
        self.local_times: dict[str, datetime] = {}
        self.steam_times: dict[str, datetime] = {}
        self._headers = [tr(key) for key in (
            "mod_update_col_name", "mod_update_col_local", "mod_update_col_steam", "mod_update_col_type",
            "mod_update_col_enabled",
        )]
        self._type_names = {kind: tr(key) for kind, key in (
            (ModType.CORE, "mod_type_core"), (ModType.DLC, "mod_type_dlc"),
            (ModType.WORKSHOP, "mod_type_workshop"), (ModType.LOCAL, "mod_type_local"),
        )}
        self._enabled_text = (tr("no"), tr("yes"))
        self._unknown_time = tr("mod_update_unknown")

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if (orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole
                and 0 <= section < len(self._headers)):
            return self._headers[section]
        return None

    def _text(self, mod: Mod, column: int) -> str:
        if column == _NAME:
            return mod.display_name
        if column in (_LOCAL_UPDATE, _STEAM_UPDATE):
            local = column == _LOCAL_UPDATE
            timestamp = (self.local_times if local else self.steam_times).get(mod.id)
            if timestamp is not None:
                return timestamp.strftime("%Y-%m-%d %H:%M")
            return self._unknown_time if local else "--"
        if column == _TYPE:
            return self._type_names.get(mod.mod_type, self._type_names[ModType.LOCAL])
        return self._enabled_text[mod.is_enabled]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self._text(self.rows[index.row()], index.column())
        return None

    def column_samples(self, date: str) -> dict[int, Iterable[str]]:
        return {
            _LOCAL_UPDATE: (date, self._unknown_time),
            _STEAM_UPDATE: (date, "--"),
            _TYPE: self._type_names.values(),
            _ENABLED: self._enabled_text,
        }

    def replace_rows(self, rows: list[Mod]):
        self.beginResetModel()
        self.rows = rows
        self.positions = {mod.id: index for index, mod in enumerate(rows)}
        self.endResetModel()

    def sorted_rows(self, rows: list[Mod], column: int, descending: bool) -> list[Mod]:
        if column in (_LOCAL_UPDATE, _STEAM_UPDATE):
            times = self.local_times if column == _LOCAL_UPDATE else self.steam_times
            unknown = float("-inf")

            def key(mod):
                timestamp = times.get(mod.id)
                return timestamp.timestamp() if timestamp is not None else unknown
        else:
            collator = QCollator()
            if column == _NAME:
                def key(mod):
                    return collator.sortKey(mod.display_name)
            else:
                labels = self._type_names.values() if column == _TYPE else self._enabled_text
                ranks = {label: index for index, label in enumerate(sorted(labels, key=collator.sortKey))}

                def key(mod):
                    return ranks[self._text(mod, column)]
        return sorted(rows, key=key, reverse=descending)

    def refresh_column(self, column: int, rows: list[int]):
        # Limit Qt notifications for a large change with many disjoint rows.
        if len(rows) > 64:
            self.dataChanged.emit(self.index(min(rows), column), self.index(max(rows), column))
        else:
            for row in rows:
                index = self.index(row, column)
                self.dataChanged.emit(index, index)


class ModUpdateTable(QTableView):
    """MOD更新信息表格
    
    展示MOD的更新状态，支持：
    - 表头点击排序
    - 单行增量更新
    - 空数据状态提示
    """

    open_local_folder_requested = pyqtSignal(str)
    open_workshop_requested = pyqtSignal(str)
    copy_mod_name_requested = pyqtSignal(str)
    copy_mod_id_requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sort_column = _LOCAL_UPDATE
        self._sort_order = Qt.SortOrder.DescendingOrder

        self._rows_model = _UpdateModel(self)
        self.setModel(self._rows_model)
        self._setup_ui()
        self._connect_signals()

    def _setup_ui(self):
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.verticalHeader().hide()

        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(_NAME, QHeaderView.ResizeMode.Stretch)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(self._sort_column, self._sort_order)

        self.setShowGrid(False)
        self.setProperty(PropertyName.TABLE_TYPE.value, TableType.MOD_UPDATE.value)

    def showEvent(self, event):
        super().showEvent(event)
        self._size_columns()

    def changeEvent(self, event):
        super().changeEvent(event)
        if self.isVisible() and event.type() in (QEvent.Type.StyleChange, QEvent.Type.FontChange):
            self._size_columns()

    def _size_columns(self):
        header = self.horizontalHeader()
        option = QStyleOptionViewItem()
        self.initViewItemOption(option)
        option.features = QStyleOptionViewItem.ViewItemFeature.HasDisplay
        widest_digit = max("0123456789", key=option.fontMetrics.horizontalAdvance)
        date = "0000-00-00 00:00".replace("0", widest_digit)
        height = 0
        for column, samples in self._rows_model.column_samples(date).items():
            width = header.sectionSizeHint(column)
            for sample in samples:
                option.text = sample
                size = self.style().sizeFromContents(QStyle.ContentsType.CT_ItemViewItem, option, QSize(), self)
                width = max(width, size.width())
                height = max(height, size.height())
            header.resizeSection(column, width)
        self.verticalHeader().setDefaultSectionSize(height)

    def _connect_signals(self):
        self.horizontalHeader().sectionClicked.connect(self._on_header_clicked)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)

    def _on_header_clicked(self, column: int):
        descending = column == self._sort_column and self._sort_order == Qt.SortOrder.AscendingOrder
        self._sort_column = column
        self._sort_order = Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder
        self.horizontalHeader().setSortIndicator(column, self._sort_order)
        self._size_columns()
        self._replace_rows(self._rows_model.rows)

    # noinspection PyUnresolvedReferences
    def _context_menu(self, pos):
        index = self.indexAt(pos)
        if not index.isValid():
            return
        mod = self._rows_model.rows[index.row()]
        mod_id = mod.id
        if not mod_id:
            return

        menu = QMenu(self)
        menu.setProperty(PropertyName.MENU_TYPE.value, MenuType.CONTEXT.value)

        open_folder_action = menu.addAction(tr("open_local_folder"))
        open_folder_action.triggered.connect(lambda: self.open_local_folder_requested.emit(mod_id))

        if mod.source.is_steam_workshop:
            open_workshop_action = menu.addAction(tr("open_workshop_page"))
            open_workshop_action.triggered.connect(lambda: self.open_workshop_requested.emit(mod_id))

        menu.addSeparator()

        copy_name_action = menu.addAction(tr("copy_mod_name"))
        copy_name_action.triggered.connect(lambda: self.copy_mod_name_requested.emit(mod_id))

        copy_id_action = menu.addAction(tr("copy_mod_id"))
        copy_id_action.triggered.connect(lambda: self.copy_mod_id_requested.emit(mod_id))

        menu.exec(self.viewport().mapToGlobal(pos))

    def rowCount(self):
        return self._rows_model.rowCount()

    def set_data(self, mods: list[Mod], local_times: dict[str, datetime]):
        self._rows_model.local_times = local_times
        self._rows_model.steam_times.clear()
        self._replace_rows(mods)

    def _replace_rows(self, rows: list[Mod], *, sort: bool = True):
        model = self._rows_model
        selection = self.selectionModel().selectedRows()
        selected = model.rows[selection[0].row()].id if selection else None
        scroll = self.verticalScrollBar().value()
        if sort and rows:
            rows = model.sorted_rows(rows, self._sort_column, self._sort_order == Qt.SortOrder.DescendingOrder)
        model.replace_rows(rows)
        if (position := model.positions.get(selected)) is not None:
            self.selectRow(position)
        self.verticalScrollBar().setValue(scroll)
        self.setEnabled(bool(rows))

    def apply_changes(self, changed: set[str], removed: set[str]):
        model = self._rows_model
        if removed.isdisjoint(model.positions):
            self._refresh_column(_ENABLED, changed)
            return
        for mod_id in removed:
            model.local_times.pop(mod_id, None)
            model.steam_times.pop(mod_id, None)
        self._replace_rows([mod for mod in model.rows if mod.id not in removed],
                           sort=self._sort_column == _ENABLED and bool(changed))

    def refresh_names(self, mod_ids: set[str]):
        self._refresh_column(_NAME, mod_ids)

    def apply_steam_times(self, times: dict[str, datetime]):
        model = self._rows_model
        changed = {mod_id: timestamp for mod_id, timestamp in times.items() if mod_id in model.positions}
        model.steam_times.update(changed)
        self._refresh_column(_STEAM_UPDATE, changed)

    def _refresh_column(self, column: int, mod_ids: Iterable[str]):
        model = self._rows_model
        rows = [model.positions[mod_id] for mod_id in mod_ids if mod_id in model.positions]
        if rows:
            if self._sort_column == column:
                self._replace_rows(model.rows)
            else:
                model.refresh_column(column, rows)

    def clear_data(self):
        self.set_data([], {})


class EmptyStateWidget(QWidget):
    """空数据状态提示组件"""

    def __init__(self, base_font_size: int = 12, parent=None):
        super().__init__(parent)
        self._base_font_size = base_font_size
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        label = QLabel(tr("mod_update_empty"))
        label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.EMPTY_MESSAGE.value)
        font = label.font()
        font.setPointSize(get_calculated_font_size(self._base_font_size, FontSize.LARGE))
        label.setFont(font)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(label)


class LoadingOverlay(QWidget):
    """加载中遮罩组件"""

    def __init__(self, base_font_size: int = 12, parent=None):
        super().__init__(parent)
        self._base_font_size = base_font_size
        self._setup_ui()
        self.hide()

    def _setup_ui(self):
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAutoFillBackground(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._container = QFrame()
        self._container.setProperty(PropertyName.FRAME_TYPE.value, FrameType.LOADING_CONTAINER.value)
        container_layout = QVBoxLayout(self._container)
        container_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        container_layout.setSpacing(12)

        self._label = QLabel(tr("mod_update_loading"))
        self._label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.LOADING_LABEL.value)
        font = self._label.font()
        font.setPointSize(get_calculated_font_size(self._base_font_size, FontSize.LARGE))
        self._label.setFont(font)
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        container_layout.addWidget(self._label)

        self._status_label = QLabel()
        self._status_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.STATUS_LABEL.value)
        font = self._status_label.font()
        font.setPointSize(get_calculated_font_size(self._base_font_size, FontSize.MEDIUM))
        self._status_label.setFont(font)
        self._status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        container_layout.addWidget(self._status_label)

        self._progress_bar = QProgressBar()
        self._progress_bar.setTextVisible(False)
        self._progress_bar.setRange(0, 0)
        self._progress_bar.setFixedWidth(220)
        container_layout.addWidget(self._progress_bar, alignment=Qt.AlignmentFlag.AlignCenter)

        layout.addWidget(self._container)

    def show_overlay(self, message: str = None):
        if message:
            self._label.setText(message)
        self._progress_bar.setRange(0, 0)
        self.show()
        self.raise_()

    def set_status(self, status: str):
        self._status_label.setText(status)

    def set_progress(self, current: int, total: int):
        if total > 0:
            self._progress_bar.setRange(0, total)
            self._progress_bar.setValue(max(0, min(current, total)))
        else:
            self._progress_bar.setRange(0, 0)

    def hide_overlay(self):
        self.hide()
