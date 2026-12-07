"""Detached query data for a single background save import."""

from collections.abc import Callable, Generator
from copy import deepcopy
from dataclasses import dataclass
from functools import cached_property

from yh_mods_manager_sdk import GamePaths, Mod

from .config_manager import ConfigManager
from .id_comparer import IdComparer
from .metadata_manager import GameMetadataManager, ModMetadataManager
from .mod_manager import ModManager


@dataclass(frozen=True)
class _ConfigSnapshot:
    paths: GamePaths
    language: str
    theme: str
    font_size: int
    game_id: str

    def get_game_paths(self) -> GamePaths:
        return deepcopy(self.paths)

    def get_game_dir_path(self) -> str:
        return self.paths.game_dir_path

    def get_workshop_dir_path(self) -> str:
        return self.paths.workshop_dir_path

    def get_config_dir_path(self) -> str:
        return self.paths.game_config_dir_path

    def get_local_mod_dir_path(self) -> str:
        return self.paths.local_mod_dir_path

    def get_default_save_dir_path(self) -> str:
        return self.paths.default_save_dir_path

    def get_custom_paths(self) -> dict[str, str]:
        return self.paths.custom_paths.copy()

    def get_language(self) -> str:
        return self.language

    def get_theme(self) -> str:
        return self.theme

    def get_font_size(self) -> int:
        return self.font_size

    def get_last_game(self) -> str:
        return self.game_id


@dataclass(frozen=True)
class _ModSnapshot:
    _mods: dict[str, Mod]
    _enabled: tuple[str, ...]
    _disabled: tuple[str, ...]
    game_version: str
    _case_sensitive: bool

    @cached_property
    def id_comparer(self) -> IdComparer:
        comparer = IdComparer(case_sensitive=self._case_sensitive)
        comparer.build_from_mods(self._mods.values())
        return comparer

    def get_all_mods(self) -> list[Mod]:
        return list(self._mods.values())

    def get_enabled_mods(self) -> list[Mod]:
        return [self._mods[mod_id] for mod_id in self._enabled]

    def get_disabled_mods(self) -> list[Mod]:
        return [self._mods[mod_id] for mod_id in self._disabled]

    def get_mod_by_id(self, mod_id: str) -> Mod | None:
        return self._mods.get(mod_id)


@dataclass(frozen=True)
class SaveImportContext:
    _config: _ConfigSnapshot
    _mods: _ModSnapshot
    _games: GameMetadataManager
    _metadata: ModMetadataManager

    @classmethod
    def prepare(
        cls, config: ConfigManager, mods: ModManager, games: GameMetadataManager,
        metadata: ModMetadataManager, check_current: Callable[[], None],
    ) -> Generator[None, None, "SaveImportContext"]:
        version = mods.game_version
        config_snapshot = _ConfigSnapshot(
            config.get_game_paths().with_version(version), config.get_language(),
            config.get_theme(), config.get_font_size(), config.get_game_id(),
        )
        enabled, disabled = mods.order_snapshot()
        case_sensitive = mods.id_comparer.case_sensitive if mods.id_comparer is not None else False
        game_snapshot = deepcopy(games)
        records = yield from mods.detached_catalog_batches(check_current)
        metadata_snapshot = yield from metadata.detached_copy_batches(check_current)
        return cls(config_snapshot, _ModSnapshot(records, enabled, disabled, version, case_sensitive),
                   game_snapshot, metadata_snapshot)

    @property
    def id_comparer(self) -> IdComparer:
        return self._mods.id_comparer

    def get_config_manager(self) -> _ConfigSnapshot:
        return self._config

    def get_mod_manager(self) -> _ModSnapshot:
        return self._mods

    def get_game_metadata_manager(self) -> GameMetadataManager:
        return self._games

    def get_mod_metadata_manager(self) -> ModMetadataManager:
        return self._metadata
