"""Plugin filters for the mod lists and SDK queries."""

from collections.abc import Callable

from PyQt6.QtCore import QObject, pyqtSignal

from yh_mods_manager_sdk import Mod

from .plugin_mod_rules import matches_mod_condition


class ModFilterManager(QObject):
    filters_changed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self._filters: dict[tuple[str, str], Callable[[Mod], bool]] = {}
        self._active_filters: dict[tuple[str, str], Callable[[Mod], bool]] = {}

    def register_filter(
        self, rule_id: str, plugin_id: str, condition: Callable[[Mod], bool], description: str = "",
    ) -> bool:
        key = plugin_id, rule_id
        if key in self._filters:
            return False
        self._filters[key] = condition
        return True

    def unregister_filter(self, rule_id: str, plugin_id: str) -> bool:
        key = plugin_id, rule_id
        if key not in self._filters:
            return False
        del self._filters[key]
        self.deactivate_rule(rule_id, plugin_id)
        return True

    def unregister_plugin_filters(self, plugin_id: str) -> int:
        keys = [key for key in self._filters if key[0] == plugin_id]
        active_count = len(self._active_filters)
        for key in keys:
            del self._filters[key]
            self._active_filters.pop(key, None)
        if len(self._active_filters) != active_count:
            self.filters_changed.emit()
        return len(keys)

    def activate_rule(self, rule_id: str, plugin_id: str) -> bool:
        key = plugin_id, rule_id
        if key not in self._filters:
            return False
        if key not in self._active_filters:
            self._active_filters[key] = self._filters[key]
            self.filters_changed.emit()
        return True

    def deactivate_rule(self, rule_id: str, plugin_id: str) -> bool:
        key = plugin_id, rule_id
        if key not in self._active_filters:
            return False
        del self._active_filters[key]
        self.filters_changed.emit()
        return True

    def has_active_filters(self) -> bool:
        return bool(self._active_filters)

    def matches_active_filters(self, mod: Mod) -> bool:
        return not self._active_filters or any(
            matches_mod_condition(mod, condition, plugin_id, rule_id)
            for (plugin_id, rule_id), condition in self._active_filters.copy().items()
        )

    def filter_mods(self, mods: list[Mod]) -> list[Mod]:
        """Select matches in registration order, keeping one result per mod ID."""
        if not self._filters:
            return mods

        result = []
        matched_ids = set()
        for (plugin_id, rule_id), condition in self._filters.copy().items():
            for mod in mods:
                if mod.id not in matched_ids and matches_mod_condition(mod, condition, plugin_id, rule_id):
                    result.append(mod)
                    matched_ids.add(mod.id)
        return result
