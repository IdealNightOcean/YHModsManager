"""
菜单相关类型定义
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, List, TYPE_CHECKING

from .enum_types import ModType

if TYPE_CHECKING:
    from PyQt6.QtCore import pyqtBoundSignal
    from PyQt6.QtWidgets import QWidget
    from .config import ModProfile
    from .mod import Mod


class PluginType(Enum):
    """插件类型枚举
    
    GAME: 游戏插件，互斥，同一时间仅能启用一个
    FEATURE: 功能插件，不互斥，可同时启用多个
    """
    GAME = "game"
    FEATURE = "feature"


@dataclass
class PluginMenuItem:
    """插件菜单项"""
    id: str
    label: str
    action_id: str = ""
    shortcut: str = ""
    enabled: bool = True
    separator_before: bool = False
    submenu_items: List["PluginMenuItem"] = field(default_factory=list)


@dataclass(frozen=True)
class ProfileExport:
    """An alternate JSON export. Return an optional message about omitted contents."""

    title: str
    write: Callable[[str, "ModProfile", str], str]


@dataclass(frozen=True)
class ProfileImporter:
    """Read a named profile from a game-specific JSON file."""

    title: str
    read: Callable[[str], tuple[str, "ModProfile"]]


@dataclass(frozen=True)
class GameSettingChoice:
    key: str
    title: str
    options: tuple[tuple[str, str], ...]
    default: str


@dataclass(frozen=True)
class ItemDetails:
    """Content for the shared details panel. The item ID scopes user customization."""

    item: "Mod"
    category: str = ""
    status: str = ""
    link: tuple[str, str] | None = None
    sections: frozenset[str] | None = None


@dataclass(frozen=True)
class ToggleListEntry:
    """A row in a fixed-order list provided by the host."""

    id: str
    title: str
    icon_type: ModType
    can_toggle: bool = True
    annotation: str = ""


@dataclass(frozen=True)
class PluginPageContext:
    """Host widgets and active profile editing available to a plugin page."""

    create_toggle_lists: Callable[[str, str], "QWidget"]
    get_profile_options: Callable[[], tuple[dict[str, Any], bool]]
    set_profile_options: Callable[[dict[str, Any] | None], None]
    save_profile: Callable[[], bool]
    profile_options_changed: "pyqtBoundSignal"


@dataclass(frozen=True)
class PluginPage:
    """A page in the main window for the active game adapter."""

    id: str
    title: str
    widget_factory: Callable[[PluginPageContext], "QWidget"]
    details_signal: Callable[["QWidget"], "pyqtBoundSignal | None"] | None = None
    before_mod_sort: bool = False
