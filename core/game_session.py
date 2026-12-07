"""Apply game changes and completed scans on the application thread."""

import logging
import time
from collections.abc import Generator, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from yh_mods_manager_sdk import FeaturePlugin, GameAdapter, GameMetadata, ModMetadata, ModProfile, PluginBase

from .manager_collection import ManagerCollection
from .mod_copy import copy_mods
from .mod_service import ModService
from .save_import_context import SaveImportContext

if TYPE_CHECKING:
    from plugin_system.plugin_loader import PluginLoader
    from workers.scan_worker import ScanResult
    from .mod_types import ModStateChange

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SessionToken:
    game_id: str
    revision: int


@dataclass
class ScanApplication:
    token: SessionToken
    result: "ScanResult"
    game_metadata: GameMetadata | None = None
    mod_metadata: list[ModMetadata] = field(default_factory=list)
    position: int = 0

    @property
    def total(self) -> int:
        return min(len(self.result.mods), len(self.result.mod_metadata))


class GameSession:
    def __init__(self, loader: "PluginLoader", managers: ManagerCollection, mods: ModService):
        self._loader = loader
        self._managers = managers
        self._config = managers.get_config_manager()
        self._games = managers.get_game_metadata_manager()
        self._metadata = managers.get_mod_metadata_manager()
        self._mods = mods
        self._adapter = loader.get_current_adapter()
        self._revision = 0

    @property
    def adapter(self) -> GameAdapter | None:
        return self._adapter

    @property
    def token(self) -> SessionToken:
        return SessionToken(self._adapter.game_id if self._adapter else "", self._revision)

    def active_plugins(self) -> list[GameAdapter | FeaturePlugin]:
        providers = [self._adapter] if self._adapter is not None else []
        providers.extend(self._loader.get_available_feature_plugins().values())
        return providers

    def get_plugin_sort_order(self, enabled_order: Sequence[str]) -> list[str] | None:
        if not enabled_order:
            return None
        enabled_ids = set(enabled_order)
        mods = self._mods.all_mods
        catalog_ids = {mod.id for mod in mods}
        for provider in self.active_plugins():
            try:
                sort = provider.custom_topological_sort
                if sort is PluginBase.custom_topological_sort:
                    continue
                result = sort(copy_mods(mods), self._managers)
                if result is None:
                    continue
                order = [mod.id for mod in result]
                returned_ids = set(order)
                if len(order) == len(returned_ids) and returned_ids in (enabled_ids, catalog_ids):
                    return [mod_id for mod_id in order if mod_id in enabled_ids]
            except (Exception, SystemExit):
                logger.exception("Plugin %s failed to sort Mods", provider.PLUGIN_ID)
                continue
            logger.warning("Plugin %s returned an invalid Mod order", provider.PLUGIN_ID)
        return None

    def invalidate(self) -> SessionToken:
        self._revision += 1
        return self.token

    def activate_last_game(self) -> bool:
        available = self._loader.get_available_game_plugins()
        last_game = self._config.get_last_game()
        preferred = [
            plugin_id for plugin_id in available
            if (adapter := self._loader.get_adapter(plugin_id)) is not None and adapter.game_id == last_game
        ]
        for plugin_id in dict.fromkeys((*preferred, *available)):
            try:
                if self.activate(plugin_id):
                    return True
            except (Exception, SystemExit):
                logger.exception("Failed to activate game %s on startup", plugin_id)
        return False

    def activate(self, plugin_id: str) -> bool:
        previous_id = self.token.game_id
        if not self._loader.set_current_plugin(plugin_id, prepare=self._config.set_game_adapter):
            return False

        target = self._loader.get_current_adapter()
        self._adapter = target
        self.invalidate()
        if previous_id:
            self._managers.clear_game_data(previous_id)
        self._mods.manager.clear_all()
        self._games.set_current_game(target.game_id)
        self._metadata.set_current_game(target.game_id)
        self._config.set_last_game(target.game_id)
        return True

    def prepare_scan(self, token: SessionToken, result: "ScanResult") -> ScanApplication | None:
        if token != self.token or self._adapter is None:
            return None
        application = ScanApplication(token, result)
        if result.game_metadata is not None:
            try:
                metadata = self._adapter.update_game_metadata(result.game_metadata, self._managers)
                if isinstance(metadata, GameMetadata):
                    application.game_metadata = metadata
                elif metadata is not None:
                    logger.warning("Invalid game metadata for %s", token.game_id)
            except (Exception, SystemExit):
                logger.exception("Game metadata update failed for %s", token.game_id)
        return application if token == self.token else None

    def advance_scan(self, application: ScanApplication) -> bool:
        if application.token != self.token:
            return False
        deadline = time.monotonic() + 0.012
        adapter = self._adapter
        end = min(application.position + 40, application.total)
        while application.position < end and time.monotonic() < deadline:
            if application.token.revision != self._revision:
                return False
            index = application.position
            mod = application.result.mods[index]
            metadata = application.result.mod_metadata[index]
            if metadata is not None:
                try:
                    updated = adapter.update_mod_metadata(mod, metadata, self._managers)
                    if isinstance(updated, ModMetadata) and updated.mod_id == mod.id:
                        application.mod_metadata.append(updated)
                    elif updated is not None:
                        logger.warning("Invalid Mod metadata for %s", mod.id)
                except (Exception, SystemExit):
                    logger.exception("Mod metadata update failed for %s", mod.id)
            application.position += 1
        return application.token == self.token

    def commit_scan(self, application: ScanApplication, profile: ModProfile | None) -> "ModStateChange | None":
        token = application.token
        if token != self.token or application.position < application.total:
            return None
        case_sensitive = self._adapter.is_case_sensitive_id()
        if token != self.token:
            return None

        def publish_metadata():
            self._managers.clear_game_data(token.game_id)
            self._games.set_current_game(token.game_id)
            self._metadata.set_current_game(token.game_id)
            if application.game_metadata is not None:
                self._games.receive_metadata(token.game_id, application.game_metadata)
            self._metadata.receive_batch_metadata(token.game_id, application.mod_metadata)

        result = application.result
        change = self._mods.replace_scanned_mods(
            result.mods, case_sensitive, result.game_version, profile, publish_metadata=publish_metadata,
        )
        return change if token == self.token else None

    def prepare_save_import(self) -> Generator[None, None, SaveImportContext]:
        manager = self._mods.manager
        token = self.token
        catalog = manager.resolver
        order = manager.order_snapshot()
        revision = self._mods.revision
        content_revision = manager.content_revision
        metadata_revision = self._metadata.revision

        def check_current():
            if metadata_revision != self._metadata.revision:
                raise RuntimeError("Mod metadata changed while preparing the save import")
            if (token != self.token or catalog is not manager.resolver or order != manager.order_snapshot()
                    or revision != self._mods.revision or content_revision != manager.content_revision):
                raise RuntimeError("Mod catalog changed while preparing the save import")

        return (yield from SaveImportContext.prepare(self._config, manager, self._games, self._metadata, check_current))
