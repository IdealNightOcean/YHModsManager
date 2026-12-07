from dataclasses import replace
from typing import Optional, TYPE_CHECKING

from PyQt6.QtCore import (
    QAbstractListModel, QEvent, QModelIndex, QObject, QRunnable, QSignalBlocker, QSize, Qt, QThreadPool, QTimer, QUrl,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QCursor, QDesktopServices, QImage, QImageIOHandler, QImageReader, QPixmap
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QGroupBox,
    QFormLayout, QScrollArea, QComboBox, QLineEdit, QTextEdit, QGridLayout,
    QSizePolicy, QApplication, QSpacerItem, QListView, QAbstractItemView
)

from yh_mods_manager_sdk import ItemDetails, Mod, ModType, ModIssueStatus
from core.user_config_manager import ColorOption
from yh_mods_manager_sdk.enum_extension import EnumExtension
from yh_mods_manager_sdk.enum_types import ActionTypes
from utils.icons import get_action_icon, get_mod_type_icon
from utils.mod_ui_utils import ModUIUtils
from .buttons import ColorButton, ClearColorButton, AddColorButton, TagButton, IssueBadgeButton
from .elided_label import ElidedLabel
from ..i18n import tr
from ..styles import FlowLayout, refresh_widget_style, refresh_widgets_style, get_calculated_font_size, get_ui_constant, \
    FontSize
from ..theme_manager import get_color
from ..toast_widget import ToastManager
from yh_mods_manager_sdk.ui_enums import PropertyName, ButtonType, BadgeType, MissingState
from ..ui_enums import LocalButtonType, LabelType, WidgetType, ScrollAreaType, ComboBoxType, InputType, TextEditType

if TYPE_CHECKING:
    from core.mod_manager import ModManager
    from core.user_config_manager import UserConfigManager
    from core.config_manager import ConfigManager


_INLINE_DEPENDENCY_LIMIT = 24
_MOD_TYPE_BADGES = {
    ModType.CORE: ("mod_type_core", BadgeType.TYPE_CORE),
    ModType.DLC: ("mod_type_dlc", BadgeType.TYPE_DLC),
    ModType.WORKSHOP: ("mod_type_workshop", BadgeType.TYPE_WORKSHOP),
}


def _get_info_panel_config():
    return {
        'min_width': get_ui_constant('info_panel', 'min_width', 280),
        'max_width': get_ui_constant('info_panel', 'max_width', 450),
        'preview_image_max_height': get_ui_constant('info_panel', 'preview_image_max_height', 200),
        'tag_combo_min_width': get_ui_constant('info_panel', 'tag_combo_min_width', 150),
        'custom_name_label_min_width': get_ui_constant('info_panel', 'custom_name_label_min_width', 60),
        'note_edit_max_height': get_ui_constant('info_panel', 'note_edit_max_height', 80),
        'form_spacing': get_ui_constant('info_panel', 'form_spacing', 6),
        'main_spacing': get_ui_constant('info_panel', 'main_spacing', 10),
        'margin': get_ui_constant('info_panel', 'margin', 8),
    }


class _PreviewImageSignals(QObject):
    loaded = pyqtSignal(object, QImage)


class _PreviewImageTask(QRunnable):
    def __init__(self, request, target: QSize):
        super().__init__()
        self.request = request
        self.target = target
        self.signals = _PreviewImageSignals()

    def run(self):
        path, pixel_ratio = self.request
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        source = reader.size()
        target = QSize(self.target)
        if reader.transformation() & QImageIOHandler.Transformation.TransformationRotate90:
            target.transpose()
        aspect = Qt.AspectRatioMode.KeepAspectRatio
        if source.isValid() and (source.width() > target.width() or source.height() > target.height()):
            scaled = source.scaled(target, aspect)
            reader.setScaledSize(QSize(max(1, scaled.width()), max(1, scaled.height())))
        image = reader.read()
        if not image.isNull():
            if image.width() > self.target.width() or image.height() > self.target.height():
                image = image.scaled(self.target, aspect, Qt.TransformationMode.SmoothTransformation)
            image.setDevicePixelRatio(pixel_ratio)
        self.signals.loaded.emit(self.request, image)


class _DependencyListModel(QAbstractListModel):
    def __init__(self, dependencies, resolve, parent):
        super().__init__(parent)
        self._dependencies = dependencies
        self._resolve = resolve

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._dependencies)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role not in (
            Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.ForegroundRole,
        ):
            return None
        dep_id = self._dependencies[index.row()]
        _, mod = self._resolve(dep_id)
        if role == Qt.ItemDataRole.ForegroundRole:
            return None if mod else QColor(get_color("error"))
        return f"📦 {mod.display_name}" if mod else f"❌ {dep_id}"

    def dependency(self, index):
        return self._resolve(self._dependencies[index.row()])


class InfoPanel(QWidget):
    metadata_changed = pyqtSignal(str, str)
    locate_mod_requested = pyqtSignal(str)

    def __init__(self, mod_manager: 'ModManager', user_config: 'UserConfigManager',
                 base_font_size: int = 14, config_manager: 'ConfigManager' = None, parent=None, *, page_id=""):
        super().__init__(parent)
        self.mod_manager = mod_manager
        self.user_config = user_config
        self.base_font_size = base_font_size
        self._config_manager = config_manager
        self._current_mod: Optional[Mod] = None
        self._page_id = page_id
        self._item_details: ItemDetails | None = None
        self._details_url = QUrl()
        self._config = _get_info_panel_config()
        self._preview_request = None
        self._preview_inflight = False
        self._preview_image = QImage()

        self._init_ui()

    def _init_ui(self):
        self.setMinimumWidth(self._config['min_width'])
        self.setMaximumWidth(self._config['max_width'])

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(self._config['margin'], self._config['margin'], self._config['margin'],
                                       self._config['margin'])
        main_layout.setSpacing(self._config['main_spacing'])

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setFrameShape(self.scroll_area.Shape.NoFrame)

        self.scroll_content = QWidget()
        self.scroll_content.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        scroll_layout = QVBoxLayout(self.scroll_content)
        scroll_layout.setContentsMargins(0, 0, 0, 0)
        scroll_layout.setSpacing(self._config['main_spacing'])

        self._create_basic_info_group(scroll_layout)
        self._create_file_info_group(scroll_layout)
        self._create_load_req_group(scroll_layout)
        self._create_official_tags_group(scroll_layout)
        self._create_tags_group(scroll_layout)
        self._create_color_group(scroll_layout)
        self._create_note_group(scroll_layout)
        self._create_ignore_issues_group(scroll_layout)
        self._create_description_group(scroll_layout)

        scroll_layout.addStretch()
        self.scroll_area.setWidget(self.scroll_content)
        main_layout.addWidget(self.scroll_area)

        self._refresh_styles()

    def _create_basic_info_group(self, scroll_layout):
        self.basic_group = QGroupBox(tr("group_basic_info"))
        self.basic_group.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        basic_layout = QVBoxLayout(self.basic_group)
        basic_layout.setSpacing(self._config['form_spacing'])

        self.preview_image_label = QLabel()
        self.preview_image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_image_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.preview_image_label.setScaledContents(False)
        self.preview_image_label.setMaximumHeight(self._config['preview_image_max_height'])
        self.preview_image_label.installEventFilter(self)
        self.preview_image_label.hide()
        basic_layout.addWidget(self.preview_image_label)

        form_layout = QFormLayout()
        self._basic_form = form_layout
        form_layout.setSpacing(self._config['form_spacing'])
        form_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        label_min_width = self._config.get('form_label_min_width', 70)

        self.name_title_label = QLabel(tr("info_name") + ":")
        self.name_title_label.setMinimumWidth(label_min_width)
        self.name_label = ElidedLabel("--")
        self.name_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.INFO_NAME.value)
        self.name_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        form_layout.addRow(self.name_title_label, self.name_label)

        self.id_title_label = QLabel("ID:")
        self.id_title_label.setMinimumWidth(label_min_width)
        self.id_label = ElidedLabel("--")
        self.id_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        form_layout.addRow(self.id_title_label, self.id_label)

        self.type_container = QWidget()
        self.type_container.setProperty(PropertyName.WIDGET_TYPE.value, WidgetType.TRANSPARENT_CONTAINER.value)
        self.type_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        type_layout = QHBoxLayout(self.type_container)
        type_layout.setContentsMargins(0, 0, 0, 0)
        type_layout.setSpacing(4)
        self.type_icon_label = QLabel()
        self.type_icon_label.setFixedSize(get_ui_constant('info_panel', 'type_icon_size', 16), get_ui_constant('info_panel', 'type_icon_size', 16))
        self.type_icon_label.hide()
        type_layout.addWidget(self.type_icon_label)
        self.type_badge = ElidedLabel("--")
        self.type_badge.setProperty(PropertyName.BADGE_TYPE.value, BadgeType.TYPE_LOCAL.value)
        type_layout.addWidget(self.type_badge)
        type_layout.addStretch()
        self.type_title_label = QLabel(tr("info_type") + ":")
        self.type_title_label.setMinimumWidth(label_min_width)
        form_layout.addRow(self.type_title_label, self.type_container)

        basic_layout.addLayout(form_layout)
        scroll_layout.addWidget(self.basic_group)
        if self._page_id:
            self.details_status_label = QLabel()
            self.details_status_label.setTextFormat(Qt.TextFormat.PlainText)
            form_layout.addRow(self.details_status_label)
            self.details_status_label.hide()

        self.version_title_label = QLabel(tr("info_version") + ":")
        self.version_title_label.setMinimumWidth(label_min_width)
        self.version_badge = ElidedLabel("--")
        self.version_badge.setProperty(PropertyName.BADGE_TYPE.value, BadgeType.VERSION.value)
        form_layout.addRow(self.version_title_label, self.version_badge)

        self.game_versions_container = QWidget()
        self.game_versions_container.setProperty(PropertyName.WIDGET_TYPE.value, WidgetType.TRANSPARENT_CONTAINER.value)
        self.game_versions_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.game_versions_layout = FlowLayout(self.game_versions_container)
        self.game_versions_layout.setSpacing(4)
        self.game_version_title_label = QLabel(tr("info_game_version") + ":")
        self.game_version_title_label.setMinimumWidth(label_min_width)
        form_layout.addRow(self.game_version_title_label, self.game_versions_container)

        self.authors_container = QWidget()
        self.authors_container.setProperty(PropertyName.WIDGET_TYPE.value, WidgetType.TRANSPARENT_CONTAINER.value)
        self.authors_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.authors_layout = FlowLayout(self.authors_container)
        self.authors_layout.setSpacing(4)
        self.author_title_label = QLabel(tr("info_author") + ":")
        self.author_title_label.setMinimumWidth(label_min_width)
        form_layout.addRow(self.author_title_label, self.authors_container)

    def _create_file_info_group(self, scroll_layout):
        self.file_group = QGroupBox(tr("group_file_info"))
        self.file_group.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        file_layout = QFormLayout(self.file_group)
        self._file_form = file_layout
        file_layout.setSpacing(6)
        file_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        self.path_label = ElidedLabel("----")
        self.path_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        file_layout.addRow(tr("info_path") + ":", self.path_label)
        font = self.path_label.font()
        font.setPointSize(get_calculated_font_size(self.base_font_size, FontSize.TINY))
        self.path_label.setFont(font)

        file_layout.addItem(QSpacerItem(0, 2))

        self.source_label = ElidedLabel("----")
        self.source_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        file_layout.addRow(tr("info_mod_source") + ":", self.source_label)
        font = self.source_label.font()
        font.setPointSize(get_calculated_font_size(self.base_font_size, FontSize.TINY))
        self.source_label.setFont(font)

        btn_layout = QHBoxLayout()
        self._open_folder_btn = QPushButton(tr("open_folder"))
        self._open_folder_btn.setIcon(get_action_icon(ActionTypes.FOLDER, 14))
        self._open_folder_btn.clicked.connect(self._open_mod_folder)
        btn_layout.addWidget(self._open_folder_btn)
        self._open_workshop_btn = QPushButton(tr("open_workshop"))
        self._open_workshop_btn.setIcon(get_action_icon(ActionTypes.STEAM, 14))
        self._open_workshop_btn.clicked.connect(self._open_workshop_page)
        btn_layout.addWidget(self._open_workshop_btn)
        btn_layout.addStretch()
        file_layout.addRow(btn_layout)
        scroll_layout.addWidget(self.file_group)
        self.file_group.hide()

    def _open_mod_folder(self):
        ModUIUtils.open_mod_folder(self._current_mod)

    def _open_workshop_page(self):
        ModUIUtils.open_workshop_page(self._current_mod)

    @staticmethod
    def _create_dep_container():
        container = QWidget()
        container.setProperty(PropertyName.WIDGET_TYPE.value, WidgetType.TRANSPARENT_CONTAINER.value)
        container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(8, 0, 0, 0)
        layout.setSpacing(2)
        return container, layout

    def _create_load_req_group(self, scroll_layout):
        self.load_req_group = QGroupBox(tr("group_load_requirements"))
        self.load_req_group.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        load_req_layout = QVBoxLayout(self.load_req_group)
        load_req_layout.setSpacing(4)

        self.depends_on_label = QLabel(tr("depends_on"))
        load_req_layout.addWidget(self.depends_on_label)
        self.depends_on_container, self.depends_on_layout = InfoPanel._create_dep_container()
        load_req_layout.addWidget(self.depends_on_container)

        self.load_before_label = QLabel(tr("load_before"))
        load_req_layout.addWidget(self.load_before_label)
        self.load_before_container, self.load_before_layout = InfoPanel._create_dep_container()
        load_req_layout.addWidget(self.load_before_container)

        self.load_after_label = QLabel(tr("load_after"))
        load_req_layout.addWidget(self.load_after_label)
        self.load_after_container, self.load_after_layout = InfoPanel._create_dep_container()
        load_req_layout.addWidget(self.load_after_container)

        self.incompatible_label = QLabel(tr("incompatible_with"))
        load_req_layout.addWidget(self.incompatible_label)
        self.incompatible_container, self.incompatible_layout = InfoPanel._create_dep_container()
        load_req_layout.addWidget(self.incompatible_container)
        scroll_layout.addWidget(self.load_req_group)
        self.load_req_group.hide()

    def _create_official_tags_group(self, scroll_layout):
        self.official_tags_group = QGroupBox(tr("info_official_tags"))
        self.official_tags_group.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        official_tags_layout = QVBoxLayout(self.official_tags_group)
        official_tags_layout.setSpacing(self._config['form_spacing'])

        self.official_tags_container = QWidget()
        self.official_tags_container.setProperty(PropertyName.WIDGET_TYPE.value, WidgetType.TRANSPARENT_CONTAINER.value)
        self.official_tags_flow_layout = FlowLayout(self.official_tags_container)
        self.official_tags_flow_layout.setSpacing(4)
        official_tags_layout.addWidget(self.official_tags_container)

        scroll_layout.addWidget(self.official_tags_group)
        self.official_tags_group.hide()

    def _create_tags_group(self, scroll_layout):
        self.tags_group = QGroupBox(tr("tag_management"))
        self.tags_group.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        tags_layout = QVBoxLayout(self.tags_group)
        tags_layout.setSpacing(self._config['form_spacing'])

        self.tags_container = QWidget()
        self.tags_container.setMinimumHeight(30)
        self.tags_container.setObjectName("info_tags_container")
        self.tags_container.setProperty(PropertyName.WIDGET_TYPE.value, WidgetType.INFO_TAGS_CONTAINER.value)
        self.tags_flow_layout = FlowLayout(self.tags_container)
        self.tags_flow_layout.setSpacing(4)
        tags_layout.addWidget(self.tags_container)

        add_tag_layout = QHBoxLayout()
        self.tag_combo = QComboBox()
        self.tag_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.tag_combo.setMinimumWidth(self._config['tag_combo_min_width'])
        self.tag_combo.setProperty(PropertyName.COMBO_BOX_TYPE.value, ComboBoxType.TAG.value)
        self.tag_combo.installEventFilter(self)
        self._refresh_tag_combo()
        self.tag_combo.currentIndexChanged.connect(self._on_tag_combo_changed)
        add_tag_layout.addWidget(self.tag_combo)

        self.custom_tag_input = QLineEdit()
        self.custom_tag_input.setPlaceholderText(tr("enter_tag_name"))
        self.custom_tag_input.setProperty(PropertyName.INPUT_TYPE.value, InputType.CUSTOM_TAG.value)
        self.custom_tag_input.returnPressed.connect(self._add_custom_tag_from_input)
        add_tag_layout.addWidget(self.custom_tag_input)
        tags_layout.addLayout(add_tag_layout)
        scroll_layout.addWidget(self.tags_group)
        self.tags_group.hide()

    def _create_color_group(self, scroll_layout):
        self.color_group = QGroupBox(tr("color_settings"))
        self.color_group.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        self.color_grid = QGridLayout()
        self.color_grid.setSpacing(self._config['margin'])
        self.color_grid.setContentsMargins(self._config['margin'], 16, self._config['margin'], self._config['margin'])
        self._refresh_color_buttons()
        self.color_group.setLayout(self.color_grid)
        scroll_layout.addWidget(self.color_group)
        self.color_group.hide()

    def _create_note_group(self, scroll_layout):
        self.note_group = QGroupBox(tr("note_settings"))
        self.note_group.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        note_layout = QVBoxLayout(self.note_group)
        note_layout.setSpacing(self._config['margin'])

        custom_name_layout = QHBoxLayout()
        self.custom_name_label = QLabel(tr("custom_name") + ":")
        self.custom_name_label.setMinimumWidth(self._config['custom_name_label_min_width'])
        self.custom_name_edit = QLineEdit()
        self.custom_name_edit.setPlaceholderText(tr("custom_name_placeholder"))
        self.custom_name_edit.textChanged.connect(self._on_custom_name_changed)
        custom_name_layout.addWidget(self.custom_name_label)
        custom_name_layout.addWidget(self.custom_name_edit)
        note_layout.addLayout(custom_name_layout)

        self.original_name_label = QLabel("")
        self.original_name_label.setTextFormat(Qt.TextFormat.PlainText)
        self.original_name_label.setWordWrap(True)
        note_layout.addWidget(self.original_name_label)

        note_input_layout = QVBoxLayout()
        note_input_layout.setSpacing(2)
        self.note_label = QLabel(tr("note") + ":")
        self.note_edit = QTextEdit()
        self.note_edit.setPlaceholderText(tr("note_placeholder"))
        self.note_edit.setMaximumHeight(self._config['note_edit_max_height'])
        self.note_edit.textChanged.connect(self._on_note_changed)
        note_input_layout.addWidget(self.note_label)
        note_input_layout.addWidget(self.note_edit)
        note_layout.addLayout(note_input_layout)
        scroll_layout.addWidget(self.note_group)
        self.note_group.hide()

    def _create_ignore_issues_group(self, scroll_layout):
        self.ignore_issues_group = QGroupBox(tr("ignore_issues"))
        self.ignore_issues_group.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        ignore_layout = QVBoxLayout(self.ignore_issues_group)
        ignore_layout.setSpacing(self._config['form_spacing'])

        self.issues_container = QWidget()
        self.issues_container.setMinimumHeight(30)
        self.issues_container.setProperty(PropertyName.WIDGET_TYPE.value, WidgetType.INFO_TAGS_CONTAINER.value)
        self.issues_flow_layout = FlowLayout(self.issues_container)
        self.issues_flow_layout.setSpacing(4)
        self._issue_buttons = {}
        for status in EnumExtension.PREDEFINE_MOD_ISSUES_STATUS:
            button = IssueBadgeButton(status, self.base_font_size)
            button.clicked.connect(lambda checked, issue=status: self._toggle_issue_ignore(issue))
            self.issues_flow_layout.addWidget(button)
            self._issue_buttons[status] = button
        ignore_layout.addWidget(self.issues_container)

        scroll_layout.addWidget(self.ignore_issues_group)
        self.ignore_issues_group.hide()

    def _create_description_group(self, scroll_layout):
        self.description_group = QGroupBox(tr("description"))
        self.description_group.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        desc_layout = QVBoxLayout(self.description_group)
        desc_layout.setSpacing(4)

        self.description_label = QLabel()
        self.description_label.setWordWrap(True)
        self.description_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        desc_layout.addWidget(self.description_label)
        if self._page_id:
            self.description_label.setTextFormat(Qt.TextFormat.PlainText)
            self.details_link_button = QPushButton()
            self.details_link_button.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.LINK.value)
            self.details_link_button.clicked.connect(lambda: QDesktopServices.openUrl(self._details_url))
            desc_layout.addWidget(self.details_link_button, alignment=Qt.AlignmentFlag.AlignLeft)
        scroll_layout.addWidget(self.description_group)
        self.description_group.hide()

    def _set_font_size(self, widget, font_size: FontSize, bold: bool = False):
        font = widget.font()
        font.setPointSize(get_calculated_font_size(self.base_font_size, font_size))
        if bold:
            font.setBold(True)
        widget.setFont(font)

    def _refresh_styles(self):
        self.setProperty(PropertyName.WIDGET_TYPE.value, WidgetType.INFO_PANEL.value)
        self.scroll_area.setProperty(PropertyName.SCROLL_AREA_TYPE.value, ScrollAreaType.INFO_PANEL.value)

        self._set_font_size(self.scroll_content, FontSize.BASE)
        self.name_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.INFO_NAME.value)
        self._set_font_size(self.name_label, FontSize.LARGE, bold=True)
        refresh_widgets_style(self.basic_group, self.description_group, self.name_label, self.type_badge)
        self._set_font_size(self.name_title_label, FontSize.TINY)
        self._set_font_size(self.type_title_label, FontSize.TINY)
        refresh_widgets_style(
            self.file_group, self.load_req_group,
            self.official_tags_group, self.tags_group, self.color_group, self.note_group,
            self.ignore_issues_group,
            self.tags_container, self.issues_container, self.official_tags_container
        )

        for label in [self.id_title_label, self.version_title_label, self.game_version_title_label, self.author_title_label]:
            self._set_font_size(label, FontSize.TINY)

        self.version_badge.setProperty(PropertyName.BADGE_TYPE.value, BadgeType.VERSION.value)
        refresh_widgets_style(self.version_badge, self._open_folder_btn, self._open_workshop_btn)

        for btn in [self._open_folder_btn, self._open_workshop_btn]:
            self._set_font_size(btn, FontSize.TINY)

        for label in [self.depends_on_label, self.load_before_label, self.load_after_label, self.incompatible_label]:
            label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.DEP_LABEL.value)
            self._set_font_size(label, FontSize.TINY)

        refresh_widget_style(self.custom_name_edit)

        for label in [self.custom_name_label, self.note_label]:
            self._set_font_size(label, FontSize.TINY)

        self.original_name_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.ORIGINAL_NAME.value)
        self._set_font_size(self.original_name_label, FontSize.SMALL)

        self.note_edit.setProperty(PropertyName.TEXT_EDIT_TYPE.value, TextEditType.NOTE_EDIT.value)

        refresh_widgets_style(self.tag_combo, self.custom_tag_input)

    def _on_tag_combo_changed(self, index: int):
        if index <= 0:
            return
        tag = self.tag_combo.itemData(index)
        with QSignalBlocker(self.tag_combo):
            self.tag_combo.setCurrentIndex(0)
        self._set_tag(tag, present=True)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Wheel and obj == self.tag_combo:
            return True
        if obj == self.preview_image_label and event.type() == QEvent.Type.Resize:
            self._display_preview_image()
        return super().eventFilter(obj, event)

    def _add_custom_tag_from_input(self):
        if not self._current_mod:
            return
        tag = self.custom_tag_input.text().strip()
        if not tag:
            return
        self.custom_tag_input.clear()
        self._set_tag(tag, present=True)

    def _set_tag(self, tag: str | None, *, present: bool):
        mod = self._current_mod
        if mod is None or not tag or (tag in mod.tags) == present:
            return
        if present:
            mod.add_tag(tag)
        else:
            mod.remove_tag(tag)
        self._refresh_tags_display()
        self._save_custom_metadata(mod, "tags")

    def _create_tag_button(self, tag: str) -> QPushButton:
        tag_color = self.user_config.get_tag_color(tag) or get_color('tag_default')
        display_tag = tr(tag) if tag.startswith("tag_") else tag
        btn = TagButton(display_tag, tag_color, self.base_font_size)
        btn.setToolTip(tr("click_to_remove_tag"))
        btn.clicked.connect(lambda checked, t=tag: self._set_tag(t, present=False))
        return btn

    def _refresh_official_tags_display(self, mod: Mod):
        tags = (mod.official_tags or ()) if self._is_section_visible("official_tags") else ()
        self._set_badges(self.official_tags_flow_layout, tags, BadgeType.OFFICIAL_TAG)
        self.official_tags_group.setVisible(bool(tags))

    @staticmethod
    def _set_badges(layout: FlowLayout, values, badge_type: BadgeType):
        layout.clear()
        for value in values:
            badge = ElidedLabel(str(value))
            badge.setProperty(PropertyName.BADGE_TYPE.value, badge_type.value)
            refresh_widget_style(badge)
            layout.addWidget(badge)

    def _refresh_tags_display(self):
        self.tags_flow_layout.clear()

        if not self._is_section_visible("tags"):
            self.tags_group.hide()
            return

        if not self._current_mod:
            self.tags_group.hide()
            return

        self.tags_group.show()

        if self._current_mod.tags:
            for tag in sorted(self._current_mod.tags):
                btn = self._create_tag_button(tag)
                self.tags_flow_layout.addWidget(btn)
        else:
            no_tags_label = QLabel(tr("no_tags"))
            no_tags_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.NO_TAGS.value)
            font = no_tags_label.font()
            font.setPointSize(get_calculated_font_size(self.base_font_size, FontSize.TINY))
            no_tags_label.setFont(font)
            self.tags_flow_layout.addWidget(no_tags_label)

    def refresh_issue_badges(self):
        mod = self._current_mod
        visible = mod is not None and self._is_section_visible("ignore_issues")
        self.ignore_issues_group.setVisible(visible)
        if not visible:
            return
        for issue_status, button in self._issue_buttons.items():
            button.set_issue_state(
                tr(EnumExtension.get_issue_label_key(issue_status)),
                mod.custom_meta.is_issue_ignored(issue_status),
                mod.has_issue(issue_status),
            )

    def _toggle_issue_ignore(self, issue_status: ModIssueStatus):
        if not self._current_mod:
            return

        mod = self._current_mod
        metadata = mod.custom_meta
        if metadata.is_issue_ignored(issue_status):
            metadata.unignore_issue(issue_status)
        else:
            metadata.ignore_issue(issue_status)
        self.refresh_issue_badges()
        self._save_custom_metadata(mod, "ignored_issues")

    def set_mod_color(self, color: Optional[str]):
        item = self._current_mod
        if item is None or item.custom_color == color:
            return
        item.custom_color = color
        self._save_custom_metadata(item, "custom_color")

    def _save_custom_metadata(self, item: Mod, field: str):
        if self._page_id:
            self.mod_manager.update_page_item_metadata(self._page_id, item)
        else:
            self.mod_manager.update_mod_metadata(item)
        self.metadata_changed.emit(item.id, field)

    def _on_custom_name_changed(self, text: str):
        mod = self._current_mod
        name = text.strip() or None
        if mod is None or mod.custom_name == name:
            return
        mod.custom_name = name
        self._refresh_display_name(mod)
        self._save_custom_metadata(mod, "custom_name")

    def _on_note_changed(self):
        mod = self._current_mod
        note = self.note_edit.toPlainText().strip() or None
        if mod is None or mod.note == note:
            return
        mod.note = note
        self._save_custom_metadata(mod, "note")

    def _add_custom_color(self):
        from PyQt6.QtWidgets import QColorDialog
        color = QColorDialog.getColor()
        if color.isValid():
            color_hex = color.name()
            if self.user_config.add_color(ColorOption(f"custom_{color_hex}", color_hex)):
                self._refresh_color_buttons()

    def _refresh_color_buttons(self):
        while self.color_grid.count():
            item = self.color_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        col, row, max_cols = 0, 0, 6
        for color_option in self.user_config.get_enabled_colors():
            btn = ColorButton(color_option.color)
            btn.setToolTip(color_option.custom_name or tr(color_option.name_key))
            btn.clicked.connect(lambda checked, c=color_option.color: self.set_mod_color(c))
            self.color_grid.addWidget(btn, row, col)

            if not self.user_config.is_default_color(color_option):
                delete_btn = QPushButton("×")
                delete_btn.setFixedSize(get_ui_constant('info_panel', 'delete_btn_size', 12),
                                       get_ui_constant('info_panel', 'delete_btn_size', 12))
                delete_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                delete_btn.setProperty(PropertyName.BUTTON_TYPE.value, LocalButtonType.DELETE_COLOR.value)
                delete_btn.clicked.connect(lambda checked, option=color_option: self._delete_custom_color(option))
                self.color_grid.addWidget(delete_btn, row, col, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)

            col += 1
            if col >= max_cols:
                col, row = 0, row + 1

        add_color_btn = AddColorButton(self.base_font_size)
        add_color_btn.setToolTip(tr("add_custom_color"))
        add_color_btn.clicked.connect(self._add_custom_color)
        self.color_grid.addWidget(add_color_btn, row, col)
        col += 1
        if col >= max_cols:
            col, row = 0, row + 1

        clear_color_btn = ClearColorButton(self.base_font_size)
        clear_color_btn.setToolTip(tr("clear"))
        clear_color_btn.clicked.connect(lambda: self.set_mod_color(None))
        self.color_grid.addWidget(clear_color_btn, row, col)

    def _delete_custom_color(self, option: ColorOption):
        if self.user_config.remove_color(option):
            self._refresh_color_buttons()

    def _copy_mod_name(self, mod_id: str, button: QPushButton):
        if not mod_id:
            return
        mod = self.mod_manager.get_mod_by_id(mod_id)
        text = mod.display_name if mod else mod_id
        clipboard = QApplication.clipboard()
        clipboard.setText(text)
        global_pos = button.mapToGlobal(button.rect().center())
        ToastManager.show_at_click(tr("copied_to_clipboard").format(text), global_pos, duration=2000)

    def _locate_mod(self, mod_id: str):
        self.locate_mod_requested.emit(mod_id)

    def _resolve_dependency(self, dep_id):
        actual_mod_id = dep_id
        if self.mod_manager.id_comparer and self.mod_manager.id_comparer.has_original_id(dep_id):
            resolved = self.mod_manager.id_comparer.resolve_original_id(dep_id)
            if resolved:
                actual_mod_id = resolved
        return actual_mod_id, self.mod_manager.get_mod_by_id(actual_mod_id)

    def _create_dep_row(self, dep_id):
        actual_mod_id, dep_mod = self._resolve_dependency(dep_id)
        is_missing = dep_mod is None
        dep_row = QWidget()
        dep_row.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        dep_row.setProperty(PropertyName.WIDGET_TYPE.value, WidgetType.DEP_ROW.value)
        dep_row.setProperty(PropertyName.IS_MISSING.value, MissingState.TRUE.value if is_missing else MissingState.FALSE.value)
        dep_row_layout = QHBoxLayout(dep_row)
        dep_row_layout.setContentsMargins(4, 2, 4, 2)
        dep_row_layout.setSpacing(2)

        name_label = QLabel()
        name_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        name_label.setTextFormat(Qt.TextFormat.PlainText)
        name_font = name_label.font()
        name_font.setPointSize(get_calculated_font_size(self.base_font_size, FontSize.TINY))
        name_label.setFont(name_font)
        if dep_mod:
            display_text = f"📦 {dep_mod.display_name}"
            name_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.DEP_NORMAL.value)
        else:
            display_text = f"❌ {dep_id}"
            name_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.DEP_MISSING.value)
        name_label.setText(display_text)
        name_label.setToolTip(display_text)
        dep_row_layout.addWidget(name_label, 1)

        copy_icon = get_action_icon(ActionTypes.COPY, 14)
        copy_btn = QPushButton()
        copy_btn.setIcon(copy_icon)
        copy_btn.setFixedSize(get_ui_constant('info_panel', 'action_btn_size', 20),
                              get_ui_constant('info_panel', 'action_btn_size', 20))
        copy_btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        copy_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.ICON_BTN.value)
        copy_btn.clicked.connect(lambda checked, d=actual_mod_id, btn=copy_btn: self._copy_mod_name(d, btn))
        dep_row_layout.addWidget(copy_btn)

        locate_icon = get_action_icon(ActionTypes.LOCATE, 14)
        locate_btn = QPushButton()
        locate_btn.setIcon(locate_icon)
        locate_btn.setFixedSize(get_ui_constant('info_panel', 'action_btn_size', 20),
                                get_ui_constant('info_panel', 'action_btn_size', 20))
        locate_btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        locate_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.ICON_BTN.value)
        if dep_mod:
            locate_btn.clicked.connect(lambda checked, d=actual_mod_id: self._locate_mod(d))
        else:
            locate_btn.setEnabled(False)
            locate_btn.setProperty(PropertyName.IS_MISSING.value, MissingState.TRUE.value)
        dep_row_layout.addWidget(locate_btn)

        refresh_widget_style(dep_row)
        return dep_row

    def _create_dependency_list(self, dependencies, title):
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        view = QListView(container)
        model = _DependencyListModel(dependencies, self._resolve_dependency, view)
        view.setModel(model)
        view.setAccessibleName(title)
        view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        view.setUniformItemSizes(True)
        view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._set_font_size(view, FontSize.TINY)
        view.setFixedHeight((view.fontMetrics().height() + 4) * 8)
        layout.addWidget(view)

        actions = QHBoxLayout()
        actions.addStretch()
        copy = QPushButton(get_action_icon(ActionTypes.COPY, 14), "", container)
        locate = QPushButton(get_action_icon(ActionTypes.LOCATE, 14), "", container)
        for button, label in ((copy, tr("copy_mod_name")), (locate, tr("locate_mod"))):
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.setEnabled(False)
            actions.addWidget(button)
        layout.addLayout(actions)

        def update_actions(index):
            copy.setEnabled(index.isValid())
            locate.setEnabled(index.isValid() and model.dependency(index)[1] is not None)

        def locate_dependency(index):
            if index.isValid():
                mod_id, mod = model.dependency(index)
                if mod is not None:
                    self._locate_mod(mod_id)

        view.selectionModel().currentChanged.connect(update_actions)
        view.activated.connect(locate_dependency)
        copy.clicked.connect(lambda: self._copy_mod_name(model.dependency(view.currentIndex())[0], copy))
        locate.clicked.connect(lambda: locate_dependency(view.currentIndex()))
        return container

    @staticmethod
    def _clear_layout(layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()

    def _is_section_visible(self, section_key: str) -> bool:
        if self._item_details:
            sections = self._item_details.sections
            if sections is not None and section_key not in sections:
                return False
            if not self._item_details.item.id and section_key in ("tags", "color", "note", "ignore_issues"):
                return False
        if self._config_manager:
            return self._config_manager.is_info_panel_section_visible(section_key)
        return True

    def _set_preview_image(self, path: str | None, *, refresh=False):
        request = (str(path), self.devicePixelRatioF()) if path else None
        if not refresh and request == self._preview_request:
            return
        self._preview_request = request
        self._preview_image = QImage()
        self.preview_image_label.clear()
        self.preview_image_label.hide()
        if request is not None and not self._preview_inflight:
            self._start_preview_image()

    def _start_preview_image(self):
        request = self._preview_request
        pixel_ratio = request[1]
        target = QSize(round(self._config['max_width'] * pixel_ratio),
                       round(self._config['preview_image_max_height'] * pixel_ratio))
        task = _PreviewImageTask(request, target)
        task.signals.loaded.connect(self._preview_image_loaded)
        self._preview_inflight = True
        QThreadPool.globalInstance().start(task)

    def _preview_image_loaded(self, request, image):
        self._preview_inflight = False
        if request is self._preview_request:
            self._preview_image = image
            if not image.isNull():
                self.preview_image_label.show()
                self._display_preview_image()
        elif self._preview_request is not None:
            self._start_preview_image()

    def _display_preview_image(self):
        image = self._preview_image
        if image.isNull():
            return
        width = max(1, round(self.preview_image_label.contentsRect().width() * image.devicePixelRatio()))
        if image.width() > width:
            image = image.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)
        pixmap = QPixmap.fromImage(image)
        self.preview_image_label.setPixmap(pixmap)

    def _set_load_requirements(self, mod: Mod | None):
        visible = mod is not None and self._is_section_visible("load_requirements")
        self.load_req_group.setVisible(visible)
        sections = (
            (self.depends_on_label, self.depends_on_container, self.depends_on_layout, "depended_modules"),
            (self.load_before_label, self.load_before_container, self.load_before_layout, "load_before"),
            (self.load_after_label, self.load_after_container, self.load_after_layout, "load_after"),
            (self.incompatible_label, self.incompatible_container, self.incompatible_layout, "incompatible_modules"),
        )
        for label, container, layout, field in sections:
            InfoPanel._clear_layout(layout)
            dependencies = getattr(mod, field) if visible else ()
            label.setVisible(bool(dependencies))
            container.setVisible(bool(dependencies))
            if len(dependencies) > _INLINE_DEPENDENCY_LIMIT:
                layout.addWidget(self._create_dependency_list(dependencies, label.text()))
            else:
                for dep_id in dependencies:
                    layout.addWidget(self._create_dep_row(dep_id))

    def _set_description(self, description: str):
        visible = self._is_section_visible("description")
        description = description if visible else ""
        self.description_label.setText(description)
        self.description_label.setVisible(bool(description))
        self.description_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.DESCRIPTION.value)
        self._set_font_size(self.description_label, FontSize.BASE)
        has_link = False
        if self._page_id:
            link = self._item_details.link if visible and self._item_details else None
            text, address = link or ("", "")
            self._details_url = QUrl(address)
            has_link = bool(text and self._details_url.host() and self._details_url.scheme() in ("http", "https"))
            self.details_link_button.setText(text)
            self.details_link_button.setVisible(has_link)
        self.description_group.setVisible(bool(description) or has_link)

    def set_item_details(self, details: ItemDetails | None):
        previous_id = self.get_current_mod_id()
        self._item_details = details
        item = details.item if details else None
        if item is not None and item.id:
            metadata = self.mod_manager.get_page_item_metadata(self._page_id, item.id)
            item = replace(item, custom_meta=metadata)
        self._render_item(item)
        if previous_id != self.get_current_mod_id():
            self.scroll_area.verticalScrollBar().setValue(0)

    def set_current_mod(self, mod: Optional[Mod]):
        self._render_item(mod)

    def _refresh_display_name(self, mod: Mod):
        self.name_label.setText(mod.display_name)
        self.original_name_label.setText(f"({tr('original_name')}: {mod.name})" if mod.custom_name else "")
        self.original_name_label.setVisible(bool(mod.custom_name))

    def _set_note_fields(self, mod: Mod | None):
        name = (mod.custom_name or "") if mod is not None else ""
        note = (mod.note or "") if mod is not None else ""
        with QSignalBlocker(self.custom_name_edit), QSignalBlocker(self.note_edit):
            if self.custom_name_edit.text() != name:
                self.custom_name_edit.setText(name)
            if self.note_edit.toPlainText() != note:
                self.note_edit.setPlainText(note)

    def _render_item(self, mod: Optional[Mod]):
        new_item = self._current_mod is not mod
        self._current_mod = mod
        if self._page_id:
            self.basic_group.setVisible(mod is not None)
            status = self._item_details.status if self._item_details else ""
            self.details_status_label.setText(status)
            self.details_status_label.setVisible(bool(status))
            for field, value in (
                (self.id_label, mod.original_id if mod else ""),
                (self.version_badge, mod.version if mod else ""),
                (self.game_versions_container, mod.supported_versions if mod else ()),
                (self.authors_container, mod.authors if mod else ()),
            ):
                self._basic_form.setRowVisible(field, bool(value))

        if mod is None:
            self.name_label.setText("--")
            self.id_label.setText("--")
            self.type_badge.setText("--")
            self.type_icon_label.hide()
            self.version_badge.setText("--")
            self.game_versions_layout.clear()
            self.authors_layout.clear()
            self.path_label.setText("----")
            self.source_label.setText("----")
            self._open_workshop_btn.setVisible(False)
            self._set_preview_image(None)
            self.file_group.hide()
            self._set_load_requirements(None)
            self.official_tags_group.hide()
            self.tags_group.hide()
            self.tags_flow_layout.clear()
            self.color_group.hide()
            self.note_group.hide()
            self.ignore_issues_group.hide()
            self._set_note_fields(None)
            self.original_name_label.hide()
            self._set_description("")
            return

        self._refresh_display_name(mod)
        self.id_label.setText(mod.original_id)

        self._set_preview_image(mod.preview_image, refresh=new_item)

        type_icon = get_mod_type_icon(mod.mod_type, 16)
        self.type_icon_label.setPixmap(type_icon.pixmap(16, 16))
        self.type_icon_label.show()
        label, badge_type = _MOD_TYPE_BADGES.get(mod.mod_type, ("mod_type_local", BadgeType.TYPE_LOCAL))
        category = self._item_details.category if self._item_details else ""
        self.type_badge.setText(category or tr(label))
        self.type_badge.setProperty(PropertyName.BADGE_TYPE.value, badge_type.value)

        self.version_badge.setText(mod.version or tr("unknown"))
        self._set_badges(self.game_versions_layout, mod.supported_versions or [tr("unknown")], BadgeType.VERSION)
        self._set_badges(self.authors_layout, mod.authors or [tr("unknown")], BadgeType.AUTHOR)

        self._refresh_official_tags_display(mod)

        self.path_label.setText(mod.path)
        source_type = {"local": tr("mod_type_local"), "workshop": tr("mod_type_workshop"),
                       "builtin": tr("source_builtin")}.get(mod.source.type, mod.source.type)
        self.source_label.setText(" / ".join(value for value in (source_type, mod.source.provider, mod.source.item_id)
                                            if value))
        self._open_workshop_btn.setVisible(mod.source.is_steam_workshop)
        self._open_folder_btn.setVisible(bool(mod.path))
        if self._page_id:
            self._file_form.setRowVisible(self.path_label, bool(mod.path))
        self.file_group.setVisible(self._is_section_visible("file_info") and
                                   (not self._page_id or bool(mod.path or source_type)))

        self._set_load_requirements(mod)

        self._refresh_tags_display()
        self.refresh_issue_badges()

        self.color_group.setVisible(self._is_section_visible("color"))
        self.note_group.setVisible(self._is_section_visible("note"))
        self._set_note_fields(mod)
        self._set_description(mod.description or "")

        self._refresh_styles()

    def get_current_mod_id(self) -> Optional[str]:
        return self._current_mod.id if self._current_mod else None

    def _refresh_tag_combo(self):
        self.tag_combo.blockSignals(True)
        self.tag_combo.clear()
        self.tag_combo.addItem(tr("common_tags"), None)
        first_item = self.tag_combo.model().item(0)
        if first_item:
            first_item.setFlags(first_item.flags() & ~Qt.ItemFlag.ItemIsSelectable & ~Qt.ItemFlag.ItemIsEnabled)
        for tag_config in self.user_config.get_enabled_tags():
            display_name = tr(tag_config.name) if tag_config.name.startswith("tag_") else tag_config.name
            self.tag_combo.addItem(display_name, tag_config.name)
        self.tag_combo.setCurrentIndex(0)
        self.tag_combo.blockSignals(False)

    def refresh_theme(self):
        self._refresh_color_buttons()
        self._refresh_tag_combo()
        self._render_item(self._current_mod)
