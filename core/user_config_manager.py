"""
用户配置管理模块
管理用户自定义标签、颜色等配置
使用 JsonSerializeManager 统一管理 JSON 序列化
"""

import logging
import os
from dataclasses import dataclass
from typing import Callable, List, Mapping, Optional

from .json_serializer import get_json_manager

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TagConfig:
    """标签配置"""
    name: str
    color: str
    enabled: bool = True


@dataclass(frozen=True)
class ColorOption:
    """颜色选项"""
    name_key: str
    color: str
    enabled: bool = True
    custom_name: str = ""


@dataclass(frozen=True)
class UserConfigDefaults:
    """由展示层提供的默认值，名称保留稳定键。"""

    tags: Mapping[str, str]
    colors: Mapping[str, str]
    fallback_color: str


class UserConfigManager:
    """用户配置管理器"""

    CONFIG_FILE = "user_config.json"

    @property
    def DEFAULT_TAGS(self) -> List[TagConfig]:
        return [TagConfig(name, color) for name, color in self._defaults().tags.items()]

    @property
    def DEFAULT_COLORS(self) -> List[ColorOption]:
        return [ColorOption(name, color) for name, color in self._defaults().colors.items()]

    def __init__(self, config_dir: str = "config", *, defaults: Callable[[], UserConfigDefaults]):
        self._defaults = defaults
        self.config_dir = config_dir
        self.config_file_path = os.path.join(config_dir, self.CONFIG_FILE)
        self._dirty = False

        self._json = get_json_manager()

        self.tags: List[TagConfig] = []
        self.colors: List[ColorOption] = []
        self._load_config()

    def _load_config(self):
        data = self._json.load_from_file(self.config_file_path, default=None)

        if not isinstance(data, dict):
            file_exists = os.path.exists(self.config_file_path)
            if file_exists:
                logger.warning("Could not load user configuration from %s", self.config_file_path)
            self._reset_to_defaults(save=not file_exists)
            return
        if not data:
            self._reset_to_defaults()
            return

        tags = data.get("tags", [])
        colors = data.get("colors", [])
        legacy = data.get("custom_tag_colors", {})
        overrides = ({name: color for name, color in legacy.items() if isinstance(color, str)}
                     if isinstance(legacy, dict) else {})
        self.tags = (
            [self._deserialize_tag(tag, overrides) for tag in tags if self._valid_option(tag, "name")]
            if isinstance(tags, list) else self.DEFAULT_TAGS
        )
        self.colors = (
            [self._deserialize_color(color) for color in colors
             if self._valid_option(color, "name_key")
             and (color.get("custom_name") is None or isinstance(color["custom_name"], str))]
            if isinstance(colors, list) else self.DEFAULT_COLORS
        )
        valid = (
            isinstance(tags, list) and len(self.tags) == len(tags)
            and isinstance(colors, list) and len(self.colors) == len(colors)
            and isinstance(legacy, dict) and len(overrides) == len(legacy)
        )
        added_defaults = self._ensure_defaults()
        if not valid:
            logger.warning("Ignored invalid user configuration entries in %s", self.config_file_path)
        elif added_defaults:
            self._save_changes()

    @staticmethod
    def _valid_option(data: object, name_key: str) -> bool:
        return (
            isinstance(data, dict)
            and isinstance(data.get(name_key), str)
            and isinstance(data.get("color", ""), str)
            and isinstance(data.get("enabled", True), bool)
        )

    @staticmethod
    def _serialize_tag(tag: TagConfig) -> dict:
        return {"name": tag.name, "color": tag.color, "enabled": tag.enabled}

    def _deserialize_tag(self, data: dict, overrides: dict[str, str]) -> TagConfig:
        default_color = self._defaults().fallback_color
        name = data["name"]
        return TagConfig(
            name=name,
            color=overrides.get(name, data.get("color", default_color)),
            enabled=data.get("enabled", True)
        )

    @staticmethod
    def _serialize_color(color: ColorOption) -> dict:
        result = {"name_key": color.name_key, "color": color.color, "enabled": color.enabled}
        if color.custom_name:
            result["custom_name"] = color.custom_name
        return result

    def _deserialize_color(self, data: dict) -> ColorOption:
        default_color = self._defaults().fallback_color
        return ColorOption(
            name_key=data.get("name_key", ""),
            color=data.get("color", default_color),
            enabled=data.get("enabled", True),
            custom_name=data.get("custom_name") or ""
        )

    def _reset_to_defaults(self, *, save: bool = True):
        self.tags = self.DEFAULT_TAGS
        self.colors = self.DEFAULT_COLORS
        if save:
            self._save_changes()

    def _ensure_defaults(self) -> bool:
        existing_color_names = {c.name_key for c in self.colors}
        missing = [color for color in self.DEFAULT_COLORS if color.name_key not in existing_color_names]
        self.colors.extend(missing)
        return bool(missing)

    def save_config(self):
        if not self._dirty:
            return
        data = {
            "tags": [self._serialize_tag(t) for t in self.tags],
            "colors": [self._serialize_color(c) for c in self.colors],
        }
        if self._json.save_to_file(data, self.config_file_path):
            self._dirty = False

    def _save_changes(self):
        self._dirty = True
        self.save_config()

    def get_all_tags(self) -> List[TagConfig]:
        return self.tags.copy()

    def get_enabled_tags(self) -> List[TagConfig]:
        return [t for t in self.tags if t.enabled]

    def get_tag(self, name: str) -> Optional[TagConfig]:
        for tag in self.tags:
            if tag.name == name:
                return tag
        return None

    def get_tag_color(self, tag_name: str) -> Optional[str]:
        tag = self.get_tag(tag_name)
        return tag.color if tag is not None else None

    def add_tag(self, tag: TagConfig) -> bool:
        if self.get_tag(tag.name) is not None:
            return False
        self.tags.append(tag)
        self._save_changes()
        return True

    def remove_tag(self, name: str) -> bool:
        tag = self.get_tag(name)
        if tag is None:
            return False
        self.tags.remove(tag)
        self._save_changes()
        return True

    def update_tag(self, tag: TagConfig) -> bool:
        previous = self.get_tag(tag.name)
        if previous is None:
            return False
        if previous != tag:
            self.tags[self.tags.index(previous)] = tag
            self._save_changes()
        return True

    def get_all_colors(self) -> List[ColorOption]:
        return self.colors.copy()

    def get_enabled_colors(self) -> List[ColorOption]:
        return [c for c in self.colors if c.enabled]

    def add_color(self, option: ColorOption) -> bool:
        if any(color.color.casefold() == option.color.casefold() for color in self.colors):
            return False
        self.colors.append(option)
        self._save_changes()
        return True

    def is_default_color(self, option: ColorOption) -> bool:
        return option.name_key in self._defaults().colors

    def remove_color(self, option: ColorOption) -> bool:
        if option not in self.colors or self.is_default_color(option):
            return False
        self.colors.remove(option)
        self._save_changes()
        return True

    def update_color(self, previous: ColorOption, option: ColorOption) -> bool:
        if previous not in self.colors:
            return False
        proposed = option.color.casefold()
        if proposed != previous.color.casefold() and any(color.color.casefold() == proposed for color in self.colors):
            return False
        if previous != option:
            self.colors[self.colors.index(previous)] = option
            self._save_changes()
        return True

    def reset_tags_to_default(self):
        self.tags = self.DEFAULT_TAGS
        self._save_changes()

    def reset_colors_to_default(self):
        self.colors = self.DEFAULT_COLORS
        self._save_changes()


_config_instance: Optional[UserConfigManager] = None


def init_user_config(config_dir: str = "config", *, defaults: Callable[[], UserConfigDefaults]) -> UserConfigManager:
    """由 UI 初始化；提供函数以便恢复默认时读取当前主题。"""
    global _config_instance
    _config_instance = UserConfigManager(config_dir, defaults=defaults)
    return _config_instance


def get_user_config() -> UserConfigManager:
    if _config_instance is None:
        raise RuntimeError("Call init_user_config with a defaults provider before accessing user config")
    return _config_instance
