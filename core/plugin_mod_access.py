"""Expose Mod queries and application-thread commands to plugins."""

from copy import deepcopy

from PyQt6.QtCore import QCoreApplication, QThread

from yh_mods_manager_sdk import Mod

from .event_bus import PLUGIN_MOD_COMMAND
from .id_comparer import IdComparer
from .mod_copy import copy_mod, copy_mods
from .mod_service import ModService
from .mod_types import ModOperationResult


class PluginModAccess:
    def __init__(self, service: ModService):
        self._service = service

    @property
    def id_comparer(self) -> IdComparer | None:
        return deepcopy(self._service.manager.id_comparer)

    @property
    def game_version(self) -> str:
        return self._service.manager.game_version

    def get_all_mods(self) -> list[Mod]:
        return copy_mods(self._service.all_mods)

    def get_enabled_mods(self) -> list[Mod]:
        return copy_mods(self._service.get_enabled_mods())

    def get_disabled_mods(self) -> list[Mod]:
        return copy_mods(self._service.get_disabled_mods())

    def get_mod_by_id(self, mod_id: str) -> Mod | None:
        return copy_mod(self._service.get_mod_by_id(mod_id))

    def is_mod_enabled(self, mod_id: str) -> bool:
        return self._service.is_mod_enabled(mod_id)

    def get_mod_count(self) -> int:
        return self._service.manager.mod_count

    def get_enabled_count(self) -> int:
        return self._service.manager.enabled_count

    @staticmethod
    def _check_command_thread() -> None:
        app = QCoreApplication.instance()
        if app is not None and app.thread() != QThread.currentThread():
            raise RuntimeError("Plugin Mod commands must run on the application thread")

    def enable_mod(self, mod_id: str) -> bool:
        if self.is_mod_enabled(mod_id):
            return True
        return bool(self.enable_mods([mod_id]).affected_mods)

    def disable_mod(self, mod_id: str) -> bool:
        if not self.is_mod_enabled(mod_id):
            return self._service.get_mod_by_id(mod_id) is not None
        return bool(self.disable_mods([mod_id]).affected_mods)

    def move_mod(self, mod_id: str, new_index: int) -> bool:
        self._check_command_thread()
        order = self._service.enabled_mod_order
        if mod_id not in order or not 0 <= new_index < len(order):
            return False
        order.remove(mod_id)
        order.insert(new_index, mod_id)
        return self._service.reorder_enabled_mods(order, source=PLUGIN_MOD_COMMAND)

    def enable_mods(self, mod_ids: list[str], insert_pos: int = -1) -> ModOperationResult:
        self._check_command_thread()
        return self._service.enable_mods(mod_ids, insert_pos, source=PLUGIN_MOD_COMMAND)

    def disable_mods(self, mod_ids: list[str], insert_pos: int = -1) -> ModOperationResult:
        self._check_command_thread()
        return self._service.disable_mods(mod_ids, insert_pos, source=PLUGIN_MOD_COMMAND)
