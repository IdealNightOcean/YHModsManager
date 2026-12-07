"""
UI 属性枚举 - 公共子集

提供插件开发所需的 QSS 动态属性名和通用属性值枚举。
插件创建 UI 组件时，使用这些枚举来设置属性以匹配主程序样式。

使用示例：
    from yh_mods_manager_sdk import PropertyName, ButtonType

    btn = QPushButton("确定")
    btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.STANDARD.value)
"""

import enum


class PropertyName(enum.Enum):
    """QSS 动态属性名"""
    BUTTON_TYPE = "buttonType"
    LABEL_TYPE = "labelType"
    WIDGET_TYPE = "widgetType"
    DIALOG_TYPE = "dialogType"
    SCROLL_AREA_TYPE = "scrollAreaType"
    STATUS_TYPE = "statusType"
    TOGGLE_STATE = "toggleState"
    IS_MISSING = "isMissing"
    BADGE_TYPE = "badgeType"
    COMBO_BOX_TYPE = "comboBoxType"
    INPUT_TYPE = "inputType"
    TEXT_EDIT_TYPE = "textEditType"
    FRAME_TYPE = "frameType"
    LIST_WIDGET_TYPE = "listWidgetType"
    HOVER_STATE = "hoverState"
    LIST_TYPE = "listType"
    TABLE_TYPE = "tableType"
    MENU_TYPE = "menuType"


class ButtonType(enum.Enum):
    """按钮类型 - 对应 QSS QPushButton[buttonType="..."]"""
    STANDARD = "standard"
    ACCENT = "accent"
    DANGER = "danger"
    LINK = "link"
    PRIMARY = "primary"
    ICON_BTN = "icon_btn"


class ToggleState(enum.Enum):
    """开关状态 - 对应 QSS [toggleState="..."]"""
    ENABLED = "enabled"
    DISABLED = "disabled"


class MissingState(enum.Enum):
    """缺失状态 - 对应 QSS [isMissing="..."]"""
    TRUE = "true"
    FALSE = "false"


class HoverState(enum.Enum):
    """悬停状态 - 对应 QSS [hoverState="..."]"""
    TRUE = "true"
    FALSE = "false"


class LaunchMethod(enum.Enum):
    """游戏启动方式"""
    NATIVE = "native"
    STEAM = "steam"


class EventSource(enum.Enum):
    """事件源标识"""
    MAIN_WINDOW = "main_window"


class BadgeType(enum.Enum):
    """徽章类型 - 对应 QSS QLabel[badgeType="..."]"""
    VERSION = "version"
    AUTHOR = "author"
    OFFICIAL_TAG = "official_tag"
    TYPE_CORE = "type_core"
    TYPE_DLC = "type_dlc"
    TYPE_WORKSHOP = "type_workshop"
    TYPE_LOCAL = "type_local"
