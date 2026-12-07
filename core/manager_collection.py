"""Expose the current application's services to plugins."""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

from .mod_service import ModService
from .plugin_mod_access import PluginModAccess

if TYPE_CHECKING:
    from core.config_manager import ConfigManager
    from core.metadata_manager import GameMetadataManager, ModMetadataManager
    from core.mod_manager import ModManager
    from core.highlight_rule_manager import HighlightRuleManager
    from core.mod_filter_manager import ModFilterManager
    from core.id_comparer import IdComparer
    from ui.i18n import I18nManager
    from ui.theme_manager import ThemeManager


class ManagerCollection:
    def __init__(
        self, *,
        config_manager: ConfigManager | None = None,
        mod_service: ModService | None = None,
        game_metadata_manager: GameMetadataManager | None = None,
        mod_metadata_manager: ModMetadataManager | None = None,
        highlight_rule_manager: HighlightRuleManager | None = None,
        mod_filter_manager: ModFilterManager | None = None,
        i18n: I18nManager | None = None,
        theme_manager: ThemeManager | None = None,
    ):
        self._config_manager = config_manager
        self._mod_manager = PluginModAccess(mod_service) if mod_service is not None else None
        self._game_metadata_manager = game_metadata_manager
        self._mod_metadata_manager = mod_metadata_manager
        self._highlight_rule_manager = highlight_rule_manager
        self._mod_filter_manager = mod_filter_manager
        self._i18n = i18n
        self._theme_manager = theme_manager
        self._custom_managers: dict[str, Any] = {}

    @property
    def id_comparer(self) -> IdComparer | None:
        """获取ID比较工具（便捷访问）"""
        if self._mod_manager:
            return self._mod_manager.id_comparer
        return None

    def get_config_manager(self) -> ConfigManager | None:
        """获取配置管理器"""
        return self._config_manager

    def set_config_manager(self, manager: ConfigManager) -> None:
        self._config_manager = manager

    def get_mod_manager(self) -> PluginModAccess | None:
        """获取插件使用的 Mod 查询和命令。"""
        return self._mod_manager

    def set_mod_manager(self, manager: ModManager, *, service: ModService | None = None) -> None:
        self._mod_manager = PluginModAccess(service if service is not None else ModService(manager))

    def get_game_metadata_manager(self) -> GameMetadataManager | None:
        """获取游戏元数据管理器"""
        return self._game_metadata_manager

    def get_mod_metadata_manager(self) -> ModMetadataManager | None:
        """获取Mod元数据管理器"""
        return self._mod_metadata_manager

    def get_highlight_rule_manager(self) -> HighlightRuleManager | None:
        """获取高亮规则管理器"""
        return self._highlight_rule_manager

    def get_mod_filter_manager(self) -> ModFilterManager | None:
        """获取Mod过滤管理器"""
        return self._mod_filter_manager

    def get_i18n(self) -> I18nManager | None:
        """获取国际化管理器"""
        return self._i18n

    def get_theme_manager(self) -> ThemeManager | None:
        """获取主题管理器"""
        return self._theme_manager

    def register_manager(self, name: str, manager: Any) -> None:
        """注册自定义管理器"""
        self._custom_managers[name] = manager

    def get_manager(self, name: str) -> Any:
        """获取自定义管理器"""
        return self._custom_managers.get(name)

    def unregister_manager(self, name: str) -> None:
        """注销自定义管理器"""
        self._custom_managers.pop(name, None)

    def is_ready(self) -> bool:
        """检查核心管理器是否就绪"""
        return all([
            self._config_manager is not None,
            self._mod_manager is not None,
            self._game_metadata_manager is not None,
            self._mod_metadata_manager is not None,
        ])

    def clear_game_data(self, game_id: str = None) -> None:
        """清理指定游戏相关的数据
        
        Args:
            game_id: 游戏ID，为None时清理当前游戏数据
        """
        if self._game_metadata_manager:
            self._game_metadata_manager.clear_metadata(game_id)
        if self._mod_metadata_manager:
            self._mod_metadata_manager.clear_game_mods(game_id)
