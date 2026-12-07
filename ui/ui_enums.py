"""Qt style property values used by the host UI."""

import enum


class LocalButtonType(enum.Enum):
    """Host-specific QPushButton[buttonType] values."""
    COLOR_PICKER = "color_picker"
    COLOR_CLEAR = "color_clear"
    COLOR_ADD = "color_add"
    COLOR_PREVIEW = "color_preview"
    COPIED = "copied"
    DELETE_COLOR = "delete_color"


class LabelType(enum.Enum):
    """标签类型 - 对应 QSS QLabel[labelType="..."]"""
    GAME_INFO = "game_info"
    STEAM_STATUS = "steam_status"
    VALIDATION_INFO = "validation_info"
    MISSING_MOD_BULLET = "missing_mod_bullet"
    MISSING_MOD_NAME = "missing_mod_name"
    MISSING_MOD_DETAIL = "missing_mod_detail"
    INFO_NAME = "info_name"
    ORIGINAL_NAME = "original_name"
    DEP_LABEL = "dep_label"
    LIST_HEADER = "list_header"
    COUNT_WARNING = "count_warning"
    COUNT_NORMAL = "count_normal"
    COUNT_DISABLED = "count_disabled"
    EMPTY_MESSAGE = "empty_message"
    LOADING_LABEL = "loading_label"
    STATUS_LABEL = "status_label"
    PLUGIN_ITEM_BULLET = "plugin_item_bullet"
    PLUGIN_ITEM_NAME = "plugin_item_name"
    PLUGIN_ITEM_DETAIL = "plugin_item_detail"
    SETTINGS_INFO = "settings_info"
    SETTINGS_TITLE = "settings_title"
    SETTINGS_FORM_LABEL = "settings_form_label"
    DEP_MISSING = "dep_missing"
    DEP_NORMAL = "dep_normal"
    NO_TAGS = "no_tags"
    DESCRIPTION = "description"
    TOGGLE_TEXT = "toggle_text"
    SETTINGS_SUBTITLE = "settings_subtitle"
    ABOUT_TITLE = "about_title"
    ABOUT_VERSION = "about_version"
    ABOUT_DESCRIPTION = "about_description"
    ABOUT_INFO_LABEL = "about_info_label"
    ABOUT_INFO_VALUE = "about_info_value"
    ABOUT_LINK = "about_link"
    DIALOG_TITLE = "dialog_title"
    DIALOG_STATUS = "dialog_status"
    DIALOG_STATUS_SUCCESS = "dialog_status_success"
    CHANGELOG_VERSION = "changelog_version"
    CHANGELOG_DATE = "changelog_date"
    CHANGELOG_ITEM = "changelog_item"
    UPDATE_INFO = "update_info"


class WidgetType(enum.Enum):
    """控件类型 - 对应 QSS QWidget[widgetType="..."]"""
    UPDATE_TOOLBAR = "update_toolbar"
    LIST_PANEL = "list_panel"
    MISSING_MOD_ITEM = "missing_mod_item"
    PLUGIN_ITEM = "plugin_item"
    INFO_PANEL = "info_panel"
    INFO_TAGS_CONTAINER = "info_tags_container"
    DEP_ROW = "dep_row"
    TRANSPARENT_CONTAINER = "transparent_container"
    SETTINGS_STACK = "settings_stack"
    ENABLE_TOGGLE = "enable_toggle"
    SETTINGS_SECTION_ITEM = "settings_section_item"


class DialogType(enum.Enum):
    """对话框类型 - 对应 QSS QDialog[dialogType="..."]"""
    VALIDATION = "validation"


class ScrollAreaType(enum.Enum):
    """滚动区域类型 - 对应 QSS QScrollArea[scrollAreaType="..."]"""
    VALIDATION = "validation"
    INFO_PANEL = "info_panel"
    CHANGELOG = "changelog"


class ComboBoxType(enum.Enum):
    """下拉框类型 - 对应 QSS QComboBox[comboBoxType="..."]"""
    TAG = "tag"


class InputType(enum.Enum):
    """输入框类型 - 对应 QSS QLineEdit[inputType="..."]"""
    CUSTOM_TAG = "custom_tag"
    TAG = "tag"


class TextEditType(enum.Enum):
    """文本编辑框类型 - 对应 QSS QTextEdit[textEditType="..."]"""
    NOTE_EDIT = "note_edit"


class FrameType(enum.Enum):
    """框架类型 - 对应 QSS QFrame[frameType="..."]"""
    LOADING_CONTAINER = "loading_container"
    LIST_CONTAINER = "list_container"
    SEPARATOR = "separator"


class ListWidgetType(enum.Enum):
    """列表控件类型 - 对应 QSS QListWidget[listWidgetType="..."]"""
    MOD_LIST = "mod_list"


class SettingsListType(enum.Enum):
    """设置列表类型 - 对应 QSS [listType="..."]"""
    SETTINGS_NAV = "settings_nav"


class TableType(enum.Enum):
    """表格类型 - 对应 QSS [tableType="..."]"""
    MOD_UPDATE = "mod_update"


class MenuType(enum.Enum):
    """菜单类型 - 对应 QSS [menuType="..."]"""
    CONTEXT = "context"
