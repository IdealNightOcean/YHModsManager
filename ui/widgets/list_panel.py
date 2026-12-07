from typing import Optional

from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QComboBox, QFrame, QToolButton
)

from yh_mods_manager_sdk import ListType, ModType
from utils.icons import get_mod_type_icon, get_icon
from .mod_list_item import ModListDelegate, DelegateDataProvider
from ..draggable_list import DraggableListWidget
from ..i18n import tr
from ..styles import refresh_widget_style, refresh_widgets_style, get_calculated_font_size, get_ui_constant, FontSize
from ..theme_manager import get_color
from yh_mods_manager_sdk.ui_enums import PropertyName, ButtonType
from ..ui_enums import LabelType, WidgetType


def _get_list_panel_config():
    return {
        'type_filter_min_width': get_ui_constant('list_panel', 'type_filter_min_width', 80),
        'filter_mode_btn_size': get_ui_constant('list_panel', 'filter_mode_btn_size', 28),
        'margin': get_ui_constant('list_panel', 'margin', 8),
        'icon_size_medium': get_ui_constant('icon_sizes', 'medium', 16),
        'icon_size_large': get_ui_constant('icon_sizes', 'large', 20),
    }


class ListPanel(QWidget):
    enable_selected_clicked = pyqtSignal()
    enable_all_clicked = pyqtSignal()
    disable_selected_clicked = pyqtSignal()
    disable_all_clicked = pyqtSignal()
    move_up_clicked = pyqtSignal()
    move_down_clicked = pyqtSignal()
    search_changed = pyqtSignal(str)
    type_filter_changed = pyqtSignal(int)
    filter_mode_changed = pyqtSignal(bool)

    def __init__(self, list_type: ListType, base_font_size: int = 14, parent=None,
                 data_provider: DelegateDataProvider = None, *, toggle_only=False, title=None):
        super().__init__(parent)
        self.list_type = list_type
        self.base_font_size = base_font_size
        self._toggle_only = toggle_only
        self._filter_only_mode = True
        self._data_provider = data_provider or DelegateDataProvider()
        self._config = _get_list_panel_config()
        self._init_ui(title)

    def _init_ui(self, title):
        self.setProperty(PropertyName.WIDGET_TYPE.value, WidgetType.LIST_PANEL.value)
        layout = QVBoxLayout(self)
        margin = self._config['margin']
        layout.setContentsMargins(margin, margin, margin, margin)
        if title is None:
            title = tr("disabled_mods") if self.list_type == ListType.DISABLED else tr("drag_to_reorder")
        self.header_label = QLabel(title)
        self.header_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.LIST_HEADER.value)
        font = self.header_label.font()
        font.setBold(True)
        font.setPointSize(get_calculated_font_size(self.base_font_size, FontSize.SMALL))
        self.header_label.setFont(font)

        self.count_label = QLabel("")
        self.count_label.setProperty(PropertyName.LABEL_TYPE.value,
                                     LabelType.COUNT_DISABLED.value if self.list_type == ListType.DISABLED else LabelType.COUNT_NORMAL.value)
        font = self.count_label.font()
        font.setPointSize(get_calculated_font_size(self.base_font_size, FontSize.SMALL))
        self.count_label.setFont(font)

        header = QHBoxLayout()
        header.addWidget(self.header_label)
        header.addStretch()
        header.addWidget(self.count_label)
        layout.addLayout(header)
        if not self._toggle_only:
            layout.addLayout(self._create_filters())

        self.list_widget = DraggableListWidget(self.list_type, transfer_only=self._toggle_only)
        self.list_widget.setItemDelegate(ModListDelegate(self.list_widget, self.base_font_size, self._data_provider))
        self.list_widget.setUniformItemSizes(True)
        self.list_widget.setProperty("listWidgetType", "mod_list")

        self.list_container = QFrame()
        self.list_container.setProperty("frameType", "list_container")
        content = QVBoxLayout(self.list_container)
        content.setContentsMargins(0, 0, 0, 0)
        content.addWidget(self.list_widget)
        layout.addWidget(self.list_container, 1)
        layout.addLayout(self._create_action_buttons())
        self._update_list_container_style()

    def _create_filters(self):
        search_layout = QHBoxLayout()
        self.search_input = QLineEdit()
        placeholder = (
            tr("search_disabled") if self.list_type == ListType.DISABLED else tr("tip_search") + "...")
        self.search_input.setPlaceholderText(placeholder)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self.search_changed.emit)
        search_layout.addWidget(self.search_input)

        self.filter_mode_btn = QToolButton()
        btn_size = self._config['filter_mode_btn_size']
        self.filter_mode_btn.setFixedSize(btn_size, btn_size)
        self.filter_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.filter_mode_btn.setToolTip(tr("toggle_filter_mode"))
        self.filter_mode_btn.clicked.connect(self._toggle_filter_mode)
        self._update_filter_mode_icon()
        search_layout.addWidget(self.filter_mode_btn)

        self.type_filter = QComboBox()
        self.type_filter.setToolTip(tr("filter_by_type"))
        self.type_filter.addItem(tr("all_types"), None)
        self._populate_type_filter()
        self.type_filter.currentIndexChanged.connect(self.type_filter_changed.emit)
        self.type_filter.setMinimumWidth(self._config['type_filter_min_width'])
        self.type_filter.setProperty("comboBoxType", "tag")
        search_layout.addWidget(self.type_filter)
        return search_layout

    def _create_action_buttons(self):
        btn_layout = QHBoxLayout()

        if self.list_type == ListType.DISABLED:
            self.enable_btn = QPushButton(tr("enable_selected"))
            self.enable_btn.clicked.connect(self.enable_selected_clicked.emit)
            self.enable_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.STANDARD.value)
            btn_layout.addWidget(self.enable_btn)

            if not self._toggle_only:
                self.enable_all_btn = QPushButton(tr("enable_all") + " →")
                self.enable_all_btn.clicked.connect(self.enable_all_clicked.emit)
                self.enable_all_btn.setProperty("buttonType", "enable_all")
                btn_layout.addWidget(self.enable_all_btn)
        else:
            if not self._toggle_only:
                self.move_up_btn = QPushButton("↑ " + tr("move_up"))
                self.move_up_btn.clicked.connect(self.move_up_clicked.emit)
                self.move_up_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.STANDARD.value)
                btn_layout.addWidget(self.move_up_btn)

                self.move_down_btn = QPushButton("↓ " + tr("move_down"))
                self.move_down_btn.clicked.connect(self.move_down_clicked.emit)
                self.move_down_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.STANDARD.value)
                btn_layout.addWidget(self.move_down_btn)

            self.disable_btn = QPushButton(tr("disable_selected"))
            self.disable_btn.clicked.connect(self.disable_selected_clicked.emit)
            self.disable_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.STANDARD.value)
            btn_layout.addWidget(self.disable_btn)

            if not self._toggle_only:
                self.disable_all_btn = QPushButton("← " + tr("disable_all"))
                self.disable_all_btn.clicked.connect(self.disable_all_clicked.emit)
                self.disable_all_btn.setProperty("buttonType", "disable_all")
                btn_layout.addWidget(self.disable_all_btn)

        if self._toggle_only:
            btn_layout.addStretch()
        return btn_layout

    def _populate_type_filter(self):
        type_items = [
            (ModType.WORKSHOP, tr("mod_type_workshop")),
            (ModType.LOCAL, tr("mod_type_local")),
            (ModType.DLC, tr("mod_type_dlc")),
            (ModType.CORE, tr("mod_type_core")),
        ]
        for mod_type, display_name in type_items:
            icon = get_mod_type_icon(mod_type, self._config['icon_size_medium'])
            self.type_filter.addItem(icon, display_name, mod_type)

    def _toggle_filter_mode(self):
        self._filter_only_mode = not self._filter_only_mode
        self._update_filter_mode_icon()
        self.filter_mode_changed.emit(self._filter_only_mode)

    def _update_filter_mode_icon(self):
        if self._filter_only_mode:
            icon = get_icon('eye_slash', get_color('text'), self._config['icon_size_large'])
            self.filter_mode_btn.setToolTip(tr("show_all_with_mask"))
        else:
            icon = get_icon('eye_light', get_color('text'), self._config['icon_size_large'])
            self.filter_mode_btn.setToolTip(tr("show_filtered_only"))
        self.filter_mode_btn.setIcon(icon)

    def is_filter_only_mode(self) -> bool:
        return self._filter_only_mode

    def get_list_widget(self) -> DraggableListWidget:
        return self.list_widget

    def get_type_filter_value(self) -> Optional[ModType]:
        data = self.type_filter.currentData()
        return data if isinstance(data, ModType) else None

    def _update_list_container_style(self):
        refresh_widget_style(self.list_container)

    def set_count(self, count: int, issue_count: int = 0):
        if issue_count > 0:
            self.count_label.setText(f"({count} | ⚠️ {issue_count})")
            self.count_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.COUNT_WARNING.value)
        else:
            self.count_label.setText(f"({count})")
            self.count_label.setProperty(PropertyName.LABEL_TYPE.value,
                                         LabelType.COUNT_DISABLED.value if self.list_type == ListType.DISABLED else LabelType.COUNT_NORMAL.value)
        font = self.count_label.font()
        font.setPointSize(get_calculated_font_size(self.base_font_size, FontSize.SMALL))
        self.count_label.setFont(font)
        refresh_widget_style(self.count_label)

    def refresh_styles(self):
        self.header_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.LIST_HEADER.value)
        font = self.header_label.font()
        font.setBold(True)
        font.setPointSize(get_calculated_font_size(self.base_font_size, FontSize.SMALL))
        self.header_label.setFont(font)
        self._update_list_container_style()
        if self._toggle_only:
            refresh_widget_style(self.enable_btn if self.list_type == ListType.DISABLED else self.disable_btn)
            return
        refresh_widget_style(self.type_filter)

        if self.list_type == ListType.DISABLED:
            refresh_widgets_style(self.enable_btn, self.enable_all_btn)
        else:
            refresh_widgets_style(
                self.move_up_btn, self.move_down_btn,
                self.disable_btn, self.disable_all_btn
            )
