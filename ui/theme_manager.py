"""Load themes by ID and expose the active palette to the host and plugins."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from PyQt6.QtCore import QObject, pyqtSignal

from core.json_serializer import get_json_manager
from utils.file_utils import FileUtils, get_resource_path

if TYPE_CHECKING:
    from core.config_manager import ConfigManager

logger = logging.getLogger(__name__)

_THEME_SECTIONS = ("colors", "border_radius")


@dataclass(frozen=True)
class _ThemeSource:
    path: Path
    name: str


@dataclass(frozen=True)
class ThemeConfig:
    id: str
    name: str
    colors: dict[str, str] = field(default_factory=dict)
    border_radius: dict[str, int] = field(default_factory=dict)
    dependency_colors: list[str] = field(default_factory=list)


_theme_manager: ThemeManager | None = None


class ThemeManager(QObject):
    theme_changed = pyqtSignal()

    def __init__(self, config_dir: str = "config", config_manager: ConfigManager | None = None):
        super().__init__()
        self._config_manager = config_manager
        self._themes_dir = Path(config_dir).resolve() / "themes"
        self._resource_themes_dir = Path(get_resource_path("config/themes")).resolve()
        self._available_themes: dict[str, _ThemeSource] = {}
        self._json = get_json_manager()
        self._fallback_tag_default, self._fallback_dependency_colors = self._load_fallback_colors()
        self._fallback = self._load_builtin_defaults()
        self._current_theme = self._fallback
        if config_manager is not None:
            FileUtils.ensure_directory(str(self._themes_dir))
        self.refresh_themes()

    @staticmethod
    def _load_fallback_colors() -> tuple[str, list[str]]:
        from .styles import get_ui_constant_dict

        fallback = get_ui_constant_dict("fallback_colors", {})
        return (
            fallback.get("tag_default", "#9CA3AF"),
            fallback.get("dependency_colors", ["#FF6B6B", "#4ECDC4", "#45B7D1", "#96CEB4", "#FFEAA7"]),
        )

    def _load_builtin_defaults(self) -> ThemeConfig:
        path = self._resource_themes_dir / "default.json"
        data = self._json.load_from_file(str(path), default=None)
        if isinstance(data, dict) and data:
            try:
                return self._deserialize_theme("default", {**data, "name": "Default"})
            except (ValueError, TypeError):
                logger.exception("Invalid built-in theme defaults: %s", path)
        return ThemeConfig("default", "Default")

    @staticmethod
    def _theme_id(data: dict, path: Path) -> str | None:
        name = data.get("name")
        theme_id = data.get("id", name.lower() if isinstance(name, str) else path.stem)
        return theme_id if isinstance(theme_id, str) and theme_id else None

    def refresh_themes(self) -> None:
        themes = {}
        for directory in dict.fromkeys((self._resource_themes_dir, self._themes_dir)):
            for path in sorted(directory.glob("*.json")):
                data = self._json.load_from_file(str(path), default=None)
                if not isinstance(data, dict) or not data:
                    continue
                theme_id = self._theme_id(data, path)
                if theme_id is not None:
                    name = data.get("name")
                    themes[theme_id] = _ThemeSource(path, name if isinstance(name, str) else theme_id)
        self._available_themes = themes

    @staticmethod
    def _deserialize_theme(theme_id: str, data: dict) -> ThemeConfig:
        for name in _THEME_SECTIONS:
            if not isinstance(data.get(name, {}), dict):
                raise ValueError(f"Theme section must be an object: {name}")
        dependency_colors = data.get("dependency_colors", [])
        if not isinstance(dependency_colors, list) or any(not isinstance(color, str) for color in dependency_colors):
            raise ValueError("Theme dependency colors must be a list of colors")
        name = data.get("name", theme_id)
        if not isinstance(name, str):
            raise ValueError("Invalid theme name")
        return ThemeConfig(theme_id, name, data.get("colors", {}), data.get("border_radius", {}), dependency_colors)

    def get_theme_list(self) -> list[str]:
        return list(self._available_themes)

    def get_theme_name(self, theme_id: str) -> str:
        source = self._available_themes.get(theme_id)
        return source.name if source is not None else "Unknown"

    def load_theme(self, theme_id: str) -> bool:
        if theme_id not in self._available_themes:
            logger.warning("Theme '%s' not found", theme_id)
            return False
        try:
            theme = self._deserialize_theme(theme_id, self._resolve_theme_data(theme_id, set()))
        except (ValueError, TypeError) as error:
            logger.error("Failed to load theme '%s': %s", theme_id, error)
            return False

        if self._config_manager is not None and not self._config_manager.set_theme(theme_id):
            return False
        self._current_theme = theme
        self.theme_changed.emit()
        return True

    def _resolve_theme_data(self, theme_id: str, visited: set[str]) -> dict:
        if theme_id in visited:
            raise ValueError(f"Theme inheritance cycle: {theme_id}")
        source = self._available_themes.get(theme_id)
        if source is None:
            raise ValueError(f"Unknown parent theme: {theme_id}")
        data = self._json.load_from_file(str(source.path), default=None)
        if not isinstance(data, dict) or self._theme_id(data, source.path) != theme_id:
            raise ValueError(f"Invalid theme file or changed ID: {source.path}")

        parent_id = data.get("extends")
        if not parent_id:
            return data
        if not isinstance(parent_id, str):
            raise TypeError("Theme parent must be a theme ID")
        parent = self._resolve_theme_data(parent_id, visited | {theme_id})
        merged = {**parent, **data, "name": data.get("name", source.name)}
        for section in _THEME_SECTIONS:
            parent_values = parent.get(section, {})
            child_values = data.get(section, {})
            if not isinstance(parent_values, dict) or not isinstance(child_values, dict):
                raise TypeError(f"Theme section must be an object: {section}")
            merged[section] = {**parent_values, **child_values}
        return merged

    def load_saved_theme(self) -> None:
        saved = self._config_manager.get_theme() if self._config_manager is not None else "light"
        for theme_id in dict.fromkeys((saved, "light")):
            if theme_id in self._available_themes and self.load_theme(theme_id):
                return
        self._current_theme = self._fallback
        self.theme_changed.emit()

    def get_color(self, key: str) -> str:
        if key in self._current_theme.colors:
            return self._current_theme.colors[key]
        return self._fallback.colors.get(key, self.DEFAULT_COLOR)

    @property
    def DEFAULT_COLOR(self) -> str:
        return self._fallback.colors.get("tag_default", self._fallback_tag_default)

    def get_border_radius(self, key: str) -> int:
        if key in self._current_theme.border_radius:
            return self._current_theme.border_radius[key]
        return self._fallback.border_radius.get(key, 6)

    def get_all_colors(self) -> dict[str, str]:
        return {**self._fallback.colors, **self._current_theme.colors}

    def get_all_border_radius(self) -> dict[str, int]:
        return {**self._fallback.border_radius, **self._current_theme.border_radius}

    def get_dependency_colors(self) -> list[str]:
        colors = self._current_theme.dependency_colors or self._fallback.dependency_colors or self._fallback_dependency_colors
        return colors.copy()

    def get_tag_colors(self) -> dict[str, str]:
        tag_keys = [
            "tag_important", "tag_recommended", "tag_testing", "tag_dependency",
            "tag_conflict", "tag_visual", "tag_gameplay", "tag_fix",
        ]
        return {key: self.get_color(key) for key in tag_keys}

    @property
    def current_theme_name(self) -> str:
        return self._current_theme.name

    @property
    def current_theme_id(self) -> str:
        return self._current_theme.id

    @property
    def themes_dir(self) -> str:
        return str(self._themes_dir)

    def apply_theme_to_app(self) -> bool:
        from PyQt6.QtWidgets import QApplication

        from .styles import apply_theme

        app = QApplication.instance()
        if app is None:
            return False
        try:
            font_size = self._config_manager.get_font_size() if self._config_manager is not None else 14
            apply_theme(app, font_size)
        except Exception:
            logger.exception("Failed to apply theme to app")
            return False
        return True


def init_theme_manager(config_dir: str = "config", config_manager: ConfigManager | None = None) -> ThemeManager:
    global _theme_manager
    _theme_manager = ThemeManager(config_dir, config_manager)
    return _theme_manager


def get_theme_manager() -> ThemeManager:
    global _theme_manager
    if _theme_manager is None:
        _theme_manager = ThemeManager()
    return _theme_manager


def get_color(key: str) -> str:
    return get_theme_manager().get_color(key)


def get_border_radius(key: str) -> int:
    return get_theme_manager().get_border_radius(key)


def get_dependency_colors() -> list[str]:
    return get_theme_manager().get_dependency_colors()


def get_tag_colors() -> dict[str, str]:
    return get_theme_manager().get_tag_colors()
