"""
配置管理模块
使用 JsonSerializeManager 统一管理 JSON 序列化
"""

import logging
import os
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, Optional, Tuple

from yh_mods_manager_sdk import GameAdapter, GameInfo, GamePaths, Mod, ModProfile, ModType
from utils.app_info import get_app_info
from utils.file_utils import FileUtils, get_app_data_dir
from utils.profile_serializer import ProfileSerializer
from .json_serializer import get_json_manager
from .profile_history import (
    ProfileCheckpoint, list_profile_checkpoints, prune_profile_checkpoints, write_profile_checkpoint,
)
from .profile_import import ProfileImport, find_profile_replacements
from .serializers import ModCustomMetaSerializer
from .user_config_manager import UserConfigManager

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _ProfileFile:
    filename: str
    profile: ModProfile


class ConfigManager:
    """配置管理器"""

    GAME_DATA_DIR = "game_data"
    PROFILES_DIR = "profiles"
    PROFILE_HISTORY_DIR = "profile_history"
    PROFILE_HISTORY_LIMIT = 30
    APP_SETTINGS_FILE = "app_settings.json"
    BACKUP_RESTORE_JOURNAL = ".backup-restore.json"
    SKIPPED_PLUGIN_PACKAGES = "skipped_plugin_packages"
    GAME_SETTINGS_FILE = "settings.json"
    METADATA_FILE = "mod_metadata.json"
    _GAME_PATH_FIELDS = (
        "game_dir_path", "workshop_dir_path", "game_config_dir_path",
        "local_mod_dir_path", "default_save_dir_path", "custom_paths",
    )

    DEFAULT_UI_SETTINGS = {
        "language": "zh_CN",
        "theme": "light",
        "font_size": 15,
        "last_game": "",
        "window_width": 1200,
        "window_height": 700,
        "window_maximized": True,
        "disabled_feature_plugins": [],
        "confirm_plugin_removal": True,
        "delete_plugin_config": False,
        "disable_update_check": False,
        "info_panel_sections": {
            "file_info": True,
            "load_requirements": True,
            "official_tags": True,
            "tags": True,
            "color": True,
            "note": True,
            "ignore_issues": True,
            "description": True
        }
    }

    DEFAULT_GAME_SETTINGS = {
        "game_dir_path": "",
        "workshop_dir_path": "",
        "local_mod_dir_path": "",
        "game_config_dir_path": "",
        "default_save_dir_path": "",
        "last_profile": "",
        "auto_detect_paths": True,
        "disable_steam_monitor": False,
        "custom_game_name": ""
    }

    @staticmethod
    def get_saved_language(app_info=None) -> str:
        app_info = app_info if app_info is not None else get_app_info()
        config_dir = os.path.join(get_app_data_dir(), *app_info["app_paths"]["user_config"])
        json_manager = get_json_manager()
        settings = json_manager.load_with_defaults(os.path.join(config_dir, ConfigManager.APP_SETTINGS_FILE), {})
        saved = settings.get("language")
        return saved if isinstance(saved, str) else ConfigManager.DEFAULT_UI_SETTINGS["language"]

    def __init__(self, app_data_dir: str = None, game_adapter: GameAdapter | None = None,
                 game_id: str = None, *, app_info=None):
        self._app_info = app_info if app_info is not None else get_app_info()
        app_dir = str(Path(app_data_dir or get_app_data_dir()).resolve())
        self.config_dir = os.path.join(app_dir, *self._app_info["app_paths"]["user_config"])
        self.game_data_dir = os.path.join(app_dir, self.GAME_DATA_DIR)

        self.app_settings_path = os.path.join(self.config_dir, self.APP_SETTINGS_FILE)

        self._game_adapter: GameAdapter | None = None
        self._current_game_id = ""
        self._game_settings_path = None
        self._game_profiles_dir = None
        self._game_metadata_path = None

        self._json = get_json_manager()

        self._ensure_directories()

        self.app_settings = self._load_app_settings()
        self.game_settings = {}
        self._selected_profile_name = ""
        self._profiles: dict[str, _ProfileFile] = {}

        if game_adapter is not None:
            self.set_game_adapter(game_adapter)
        elif game_id:
            self._load_game(game_id, None)

    def set_game_adapter(self, game_adapter: GameAdapter):
        game_info = game_adapter.get_game_info()
        if not isinstance(game_info, GameInfo) or not isinstance(game_info.game_id, str) or not game_info.game_id.strip():
            raise ValueError("Game plugin did not provide a valid game ID")
        self._load_game(game_info.game_id, game_adapter)

    def _load_game(self, game_id: str, adapter: GameAdapter | None):
        settings_path = profiles_dir = metadata_path = None
        if game_id:
            directory = self.get_game_data_directory(game_id)
            profile_directory = directory / self.PROFILES_DIR
            FileUtils.require_local_paths(self.game_data_dir, (profile_directory, directory / self.PROFILE_HISTORY_DIR))
            settings_path = str(directory / self.GAME_SETTINGS_FILE)
            profiles_dir = str(profile_directory)
            metadata_path = str(directory / self.METADATA_FILE)

        settings = self._load_game_settings(settings_path, adapter)
        profile_files = {}
        if profiles_dir is not None:
            Path(profiles_dir).mkdir(parents=True, exist_ok=True)
            profile_files = self._load_profiles(profiles_dir, game_id)

        self._game_adapter = adapter
        self._current_game_id = game_id
        self._game_settings_path = settings_path
        self._game_profiles_dir = profiles_dir
        self._game_metadata_path = metadata_path
        self.game_settings = settings
        self._selected_profile_name = settings.get("last_profile", "")
        self._profiles = profile_files

    def get_game_data_directory(self, game_id: str) -> Path:
        if not isinstance(game_id, str) or game_id in ("", ".", ".."):
            raise ValueError("Invalid game data directory name")
        games = Path(self.game_data_dir)
        directory = games / game_id
        if directory.parent != games or directory.name != game_id:
            raise ValueError("Invalid game data directory name")
        FileUtils.require_local_paths(games, (directory,))
        return directory

    def _ensure_directories(self):
        FileUtils.require_local_paths(Path(self.game_data_dir).parent, (self.config_dir, self.game_data_dir))
        FileUtils.ensure_directory(self.config_dir)
        FileUtils.ensure_directory(self.game_data_dir)

    def _load_app_settings(self) -> dict:
        return self._read_settings(self._json, self.app_settings_path, self.DEFAULT_UI_SETTINGS)

    @staticmethod
    def _read_settings(json_manager, path: str, defaults: dict, *, known_fields: Iterable[str] | None = None) -> dict:
        settings = json_manager.load_with_defaults(path, deepcopy(defaults))
        fields = defaults if known_fields is None else known_fields
        for key in fields:
            default = defaults[key]
            if type(settings[key]) is not type(default):
                logger.warning("Ignoring invalid setting %s in %s", key, path)
                settings[key] = deepcopy(default)
        return settings

    def _load_game_settings(self, settings_path: str | None, adapter: GameAdapter | None) -> dict:
        default_settings = self.DEFAULT_GAME_SETTINGS.copy()
        if adapter is not None:
            default_settings.update(adapter.get_default_settings() or {})
        for key, default in self.DEFAULT_GAME_SETTINGS.items():
            if type(default_settings[key]) is not type(default):
                default_settings[key] = default
        if settings_path is None:
            return default_settings
        return self._read_settings(self._json, settings_path, default_settings,
                                   known_fields=self.DEFAULT_GAME_SETTINGS)

    def get_game_setting(self, key: str, default=None):
        return self.game_settings.get(key, default)

    def update_game_settings(self, values: dict) -> bool:
        if not values:
            return True
        if self._game_settings_path is None:
            return False
        settings = {**self.game_settings, **deepcopy(values)}
        if settings == self.game_settings:
            return True
        if not self._json.save_to_file(settings, self._game_settings_path):
            return False
        self.game_settings = settings
        return True

    def apply_game_settings(self, paths: GamePaths, values: dict) -> bool:
        if paths == self.get_game_paths():
            return self.update_game_settings(values)
        return self.update_game_settings({**values, **{key: getattr(paths, key) for key in self._GAME_PATH_FIELDS}})

    def get_language(self) -> str:
        return self.app_settings.get("language", "zh_CN")

    def save_app_preferences(self, *, language: str, font_size: int, disable_update_check: bool) -> bool:
        return self._update_app_settings({
            "language": language,
            "font_size": max(4, font_size),
            "disable_update_check": disable_update_check,
        })

    def get_theme(self) -> str:
        return self.app_settings.get("theme", "light")

    def set_theme(self, theme: str) -> bool:
        return self._update_app_settings({"theme": theme})

    def get_font_size(self) -> int:
        fallback = self.DEFAULT_UI_SETTINGS["font_size"]
        font_size = self.app_settings.get("font_size", fallback)
        return max(4, font_size) if type(font_size) is int and 0 <= font_size <= 256 else fallback

    def get_last_game(self) -> str:
        return self.app_settings.get("last_game", "")

    def set_last_game(self, game_id: str) -> bool:
        return self._update_app_settings({"last_game": game_id})

    def get_window_size(self) -> Tuple[int, int]:
        size = []
        for key in ("window_width", "window_height"):
            fallback = self.DEFAULT_UI_SETTINGS[key]
            value = self.app_settings.get(key, fallback)
            size.append(value if type(value) is int and 0 < value <= 16_777_215 else fallback)
        return size[0], size[1]

    def is_window_maximized(self) -> bool:
        return self.app_settings.get("window_maximized", True)

    def save_window_state(self, maximized: bool, size: tuple[int, int] | None = None) -> bool:
        changes: dict[str, int | bool] = {"window_maximized": maximized}
        if size is not None:
            changes["window_width"], changes["window_height"] = size
        return self._update_app_settings(changes)

    def get_disabled_feature_plugins(self) -> list:
        plugin_ids = self.app_settings.get("disabled_feature_plugins")
        if not isinstance(plugin_ids, list):
            return []
        return [plugin_id for plugin_id in plugin_ids if isinstance(plugin_id, str)]

    def get_skipped_plugin_packages(self) -> set[str]:
        values = self.app_settings.get(self.SKIPPED_PLUGIN_PACKAGES)
        return {value for value in values if isinstance(value, str)} if isinstance(values, list) else set()

    def set_skipped_plugin_packages(self, values: set[str]) -> bool:
        return self._update_app_settings({self.SKIPPED_PLUGIN_PACKAGES: sorted(values)})

    def get_plugin_removal_preferences(self) -> tuple[bool, bool]:
        return self.app_settings["confirm_plugin_removal"], self.app_settings["delete_plugin_config"]

    def set_plugin_removal_preferences(self, *, confirm: bool, delete_config: bool) -> bool:
        return self._update_app_settings({
            "confirm_plugin_removal": confirm,
            "delete_plugin_config": delete_config,
        })

    def _update_app_settings(self, changes: dict) -> bool:
        updated = {**self.app_settings, **changes}
        if updated == self.app_settings:
            return True
        if not self._json.save_to_file(updated, self.app_settings_path):
            return False
        self.app_settings = updated
        return True

    def set_disabled_feature_plugins(self, plugin_ids: list) -> bool:
        return self._update_app_settings({"disabled_feature_plugins": plugin_ids.copy()})

    def is_feature_plugin_disabled(self, plugin_id: str) -> bool:
        return plugin_id in self.get_disabled_feature_plugins()

    def set_feature_plugin_disabled(self, plugin_id: str, disabled: bool) -> bool:
        disabled_plugins = self.get_disabled_feature_plugins()
        if disabled:
            if plugin_id not in disabled_plugins:
                disabled_plugins.append(plugin_id)
        else:
            if plugin_id in disabled_plugins:
                disabled_plugins.remove(plugin_id)
        return self.set_disabled_feature_plugins(disabled_plugins)

    def get_info_panel_sections(self) -> dict:
        sections = self.app_settings.get("info_panel_sections")
        if not isinstance(sections, dict):
            return self.DEFAULT_UI_SETTINGS["info_panel_sections"].copy()
        return {key: visible for key, visible in sections.items() if isinstance(visible, bool)}

    def is_info_panel_section_visible(self, section_key: str) -> bool:
        sections = self.get_info_panel_sections()
        return sections.get(section_key, True)

    def set_info_panel_section_visible(self, section_key: str, visible: bool) -> bool:
        sections = self.get_info_panel_sections()
        sections[section_key] = visible
        return self._update_app_settings({"info_panel_sections": sections})

    def get_game_dir_path(self) -> str:
        return self.game_settings.get("game_dir_path", "")

    def set_game_dir_path(self, path: str):
        self.update_game_settings({"game_dir_path": path})

    def get_workshop_dir_path(self) -> str:
        return self.game_settings.get("workshop_dir_path", "")

    def get_config_dir_path(self) -> str:
        return self.game_settings.get("game_config_dir_path", "")

    def set_game_config_dir_path(self, path: str):
        self.update_game_settings({"game_config_dir_path": path})

    def get_local_mod_dir_path(self) -> str:
        return self.game_settings.get("local_mod_dir_path", "")

    def get_custom_paths(self) -> Dict[str, str]:
        paths = self.game_settings.get("custom_paths")
        if not isinstance(paths, dict):
            return {}
        return {key: path for key, path in paths.items() if isinstance(path, str)}

    def is_auto_detect_paths(self) -> bool:
        return self.game_settings.get("auto_detect_paths", True)

    def is_steam_monitor_disabled(self) -> bool:
        return self.game_settings.get("disable_steam_monitor", False)

    def is_update_check_disabled(self) -> bool:
        return self.app_settings.get("disable_update_check", False)

    def set_update_check_disabled(self, disabled: bool) -> bool:
        return self._update_app_settings({"disable_update_check": disabled})

    def get_custom_game_name(self) -> str:
        name = self.game_settings.get("custom_game_name")
        return name if isinstance(name, str) else ""

    def get_default_save_dir_path(self) -> str:
        return self.game_settings.get("default_save_dir_path", "")

    def get_display_game_name(self) -> str:
        custom_name = self.get_custom_game_name()
        if custom_name:
            return custom_name
        if self._game_adapter:
            game_info = self._game_adapter.get_game_info()
            if game_info:
                return game_info.default_name
        return ""

    def get_game_display_name(self, game_id: str, default_name: str = "") -> str:
        if game_id == self._current_game_id:
            return self.get_custom_game_name() or default_name
        try:
            path = self.get_game_data_directory(game_id) / self.GAME_SETTINGS_FILE
            FileUtils.require_local_paths(self.game_data_dir, (path,))
        except (OSError, TypeError, ValueError):
            return default_name
        name = self._json.load_with_defaults(str(path), {}).get("custom_game_name")
        return name if isinstance(name, str) and name else default_name

    def get_game_paths(self) -> GamePaths:
        return GamePaths(
            game_dir_path=self.get_game_dir_path(),
            workshop_dir_path=self.get_workshop_dir_path(),
            game_config_dir_path=self.get_config_dir_path(),
            local_mod_dir_path=self.get_local_mod_dir_path(),
            default_save_dir_path=self.get_default_save_dir_path(),
            custom_paths=self.get_custom_paths()
        )

    def get_game_dir_paths_with_detection(self) -> GamePaths:
        game_paths = self.get_game_paths()
        if not self.is_auto_detect_paths() or self._game_adapter is None:
            return game_paths
        try:
            detected = self._game_adapter.create_detector().detect_game_dir_paths()
            updates = {
                key: value for key in self._GAME_PATH_FIELDS
                if not getattr(game_paths, key) and (value := getattr(detected, key))
            }
        except (Exception, SystemExit):
            logger.exception("Plugin path detection failed")
            return game_paths
        if not self.update_game_settings(updates):
            logger.warning("Could not save detected game paths for %s", self._current_game_id)
            return game_paths
        return self.get_game_paths() if updates else game_paths

    def _load_profiles(self, directory: str, game_id: str) -> dict[str, _ProfileFile]:
        profiles = {}
        filenames = self._profile_disk_names(directory)
        for filename in filenames:
            if not filename.lower().endswith(".json"):
                continue
            filepath = os.path.join(directory, filename)
            try:
                profile_name, profile = ProfileSerializer.deserialize_saved(self._json.load_from_file(filepath))
            except ValueError as error:
                logger.warning("Skipping unsupported profile %s: %s", filepath, error)
                continue
            if profile_name in profiles:
                logger.warning("Duplicate profile name in %s: %s", filepath, profile_name)
                continue
            profiles[profile_name] = _ProfileFile(filename, profile)

        if not profiles:
            self._add_default_profile(profiles, directory, game_id, filenames)
        return profiles

    def _add_default_profile(self, profiles: dict[str, _ProfileFile], directory: str, game_id: str,
                             filenames: Iterable[str]):
        name = self._next_available_profile_name("default", {filename.casefold() for filename in filenames}, "-")
        profile = ModProfile(description="默认配置方案", game_id=game_id)
        saved = self._write_profile_file(directory, self._get_profile_filename(name), name, profile,
                                         ProfileSerializer.serialize(profile), overwrite=False)
        if saved is not None:
            profiles[name] = saved

    def create_profile(self, name: str, description: str = "", mod_order=None,
                       game_version: str = "", get_mod_by_id=None, *, game_options=None) -> Optional[ModProfile]:
        profile = ModProfile(description=description, game_id=self._current_game_id or "",
                             mod_order=list(mod_order or []), game_version=game_version,
                             game_options=deepcopy(game_options) if game_options is not None else {})
        saved = self._write_profile(name, profile, get_mod_by_id)
        if saved is not None:
            self._profiles[name] = saved
            return saved.profile
        return None

    def save_profile(self, name: str, profile: ModProfile, get_mod_by_id=None, *, overwrite=True) -> Optional[ModProfile]:
        candidate = replace(profile, modified_at=datetime.now().isoformat(),
                            game_id=self._current_game_id or profile.game_id)
        saved = self._write_profile(name, candidate, get_mod_by_id, overwrite=overwrite)
        if saved is not None:
            self._profiles[name] = saved
            return saved.profile
        return None

    @staticmethod
    def _profile_disk_names(directory: str | None) -> list[str]:
        if directory is None:
            return []
        try:
            return os.listdir(directory)
        except FileNotFoundError:
            return []

    def next_profile_name(self, base_name: str) -> str:
        base_name = base_name if base_name.strip() else "profile"
        occupied = {self._get_profile_filename(name).casefold() for name in self._profiles}
        occupied.update(name.casefold() for name in self._profile_disk_names(self._game_profiles_dir))
        return self._next_available_profile_name(base_name, occupied, "_")

    def _next_available_profile_name(self, base_name: str, occupied: set[str], separator: str) -> str:
        name = base_name
        counter = 1
        while self._get_profile_filename(name).casefold() in occupied:
            name = f"{base_name}{separator}{counter}"
            counter += 1
        return name

    def _read_profile_file(self, name: str) -> tuple[dict, ModProfile] | None:
        entry = self._profiles.get(name)
        if entry is None:
            return None
        path = os.path.join(self._game_profiles_dir, entry.filename)
        data = self._json.load_from_file(path)
        try:
            stored_name, profile = ProfileSerializer.deserialize_saved(data)
        except ValueError:
            return None
        if stored_name != name:
            return None
        return data, profile

    def _write_profile(self, name: str, profile: ModProfile, get_mod_by_id=None, *,
                       overwrite: bool = False) -> _ProfileFile | None:
        directory = self._game_profiles_dir
        if directory is None or not isinstance(name, str) or not name.strip():
            return None
        entry = self._profiles.get(name)
        if entry is not None and not overwrite:
            return None
        if entry is None:
            filename = self._get_profile_filename(name)
            if any(self._get_profile_filename(other).casefold() == filename.casefold() for other in self._profiles):
                return None
        else:
            filename = entry.filename
        try:
            occupied = [existing for existing in self._profile_disk_names(directory)
                        if existing.casefold() == filename.casefold()]
            previous = None
            if occupied:
                if occupied != [filename] or not overwrite:
                    return None
                previous = self._read_profile_file(name)
                if previous is None:
                    return None
            data = ProfileSerializer.serialize(profile, get_mod_by_id)
        except (OSError, ValueError) as error:
            logger.warning("Cannot save profile %s: %s", name, error)
            return None

        checkpoint_path = None
        if previous is not None:
            previous_data, old_profile = previous
            keys = ("description", "game_id", "game_version", "mod_order", "game_options")
            if any(previous_data.get(key) != data.get(key) for key in keys):
                checkpoint_path = write_profile_checkpoint(
                    Path(directory).parent / self.PROFILE_HISTORY_DIR, self._current_game_id,
                    name, "overwrite", old_profile, self._json,
                )
                if checkpoint_path is None:
                    return None

        saved = self._write_profile_file(directory, filename, name, profile, data, overwrite=previous is not None)
        if checkpoint_path is not None:
            if saved is not None:
                prune_profile_checkpoints(checkpoint_path.parent, self.PROFILE_HISTORY_LIMIT)
            else:
                try:
                    checkpoint_path.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Cannot remove checkpoint after a failed profile write", exc_info=True)
        return saved

    def _write_profile_file(self, directory: str, filename: str, name: str, profile: ModProfile,
                            data: dict, *, overwrite: bool) -> _ProfileFile | None:
        if not self._json.save_to_file({**data, "profile_name": name}, os.path.join(directory, filename),
                                       overwrite=overwrite):
            return None
        references = {record["id"]: record for record in data["mod_order"]}
        saved = replace(profile, mod_order=list(references), mod_references=references, game_options=data["game_options"])
        return _ProfileFile(filename, saved)

    def _profile_history_dir(self) -> Path | None:
        if self._game_profiles_dir:
            return Path(self._game_profiles_dir).parent / self.PROFILE_HISTORY_DIR
        return None

    def record_profile_checkpoint(self, name: str, reason: str, profile: ModProfile) -> bool:
        directory = self._profile_history_dir()
        if directory is None:
            return False
        if write_profile_checkpoint(directory, self._current_game_id, name, reason, profile, self._json) is None:
            return False
        prune_profile_checkpoints(directory, self.PROFILE_HISTORY_LIMIT)
        return True

    def get_profile_checkpoints(self) -> list[ProfileCheckpoint]:
        directory = self._profile_history_dir()
        if directory is None:
            return []
        return list_profile_checkpoints(directory, self._current_game_id, self.PROFILE_HISTORY_LIMIT)

    def delete_profile(self, name: str) -> Tuple[bool, Optional[str]]:
        entry = self._profiles.get(name)
        if entry is None:
            return False, None
        if self._read_profile_file(name) is None:
            return False, None

        directory = self._game_profiles_dir
        filepath = os.path.join(directory, entry.filename)
        if not FileUtils.delete_file(filepath):
            return False, None

        del self._profiles[name]
        if not self._profiles:
            self._add_default_profile(self._profiles, directory, self._current_game_id,
                                      self._profile_disk_names(directory))
        return True, next(iter(self._profiles), None)

    def rename_profile(self, old_name: str, new_name: str) -> bool:
        entry = self._profiles.get(old_name)
        if (entry is None or not isinstance(new_name, str)
                or not new_name.strip() or new_name in self._profiles):
            return False

        original = self._read_profile_file(old_name)
        if original is None:
            return False

        old_filepath = os.path.join(self._game_profiles_dir, entry.filename)
        new_filename = self._get_profile_filename(new_name)
        if entry.filename.casefold() == new_filename.casefold():
            data, profile = original
            data["profile_name"] = new_name
            if not self._json.save_to_file(data, old_filepath):
                return False
            saved = _ProfileFile(entry.filename, profile)
        else:
            saved = self._write_profile(new_name, entry.profile)
            if saved is None:
                return False
            if not FileUtils.delete_file(old_filepath, use_trash=False):
                new_filepath = os.path.join(self._game_profiles_dir, saved.filename)
                FileUtils.delete_file(new_filepath, use_trash=False)
                return False
        del self._profiles[old_name]
        self._profiles[new_name] = saved

        return True

    def get_profile(self, name: str) -> Optional[ModProfile]:
        entry = self._profiles.get(name)
        return entry.profile if entry is not None else None

    def get_active_profile(self) -> Optional[ModProfile]:
        return self.get_profile(self.get_last_profile_name())

    def get_all_profiles(self) -> Dict[str, ModProfile]:
        return {name: entry.profile for name, entry in self._profiles.items()}

    EXPORT_VERSION = "2.0"

    def can_export_data_to(self, export_path: str) -> bool:
        return self.can_write_export_at(export_path, self.config_dir, self.game_data_dir)

    @classmethod
    def can_write_export_at(cls, export_path: str | Path, config_root: str | Path, games_root: str | Path) -> bool:
        try:
            destination = Path(os.path.abspath(export_path))
            directory = destination.parent
            if destination.suffix.lower() != ".json" or not FileUtils.is_unredirected(destination):
                return False
            config_dir = Path(config_root).resolve()
            games_dir = Path(games_root).resolve()
            app_config_dir = games_dir.parent / "config"
            filename = destination.name.casefold()
            program_configs = ("app_info.json", "log_config.json", "ui_constants.json", "plugin_diagnostics.json")
            managed = (
                (directory == config_dir
                 and filename in (cls.APP_SETTINGS_FILE, UserConfigManager.CONFIG_FILE, cls.BACKUP_RESTORE_JOURNAL))
                or (directory in (config_dir, app_config_dir) and filename in program_configs)
                or (directory.parent in (config_dir, app_config_dir)
                    and directory.name.casefold() in ("themes", "i18n", "styles"))
                or directory == config_dir / "plugins"
                or (directory.parent == games_dir and filename in (cls.GAME_SETTINGS_FILE, cls.METADATA_FILE))
                or (directory.parent.parent == games_dir
                    and directory.name.casefold() in (cls.PROFILES_DIR, cls.PROFILE_HISTORY_DIR)
                    and destination.exists())
            )
        except (OSError, RuntimeError, ValueError):
            logger.warning("Cannot resolve export destination %s", export_path, exc_info=True)
            return False
        if managed:
            logger.warning("Cannot export over managed data %s", destination)
        return not managed

    def export_profile(self, name: str, export_path: str, get_mod_by_id=None) -> bool:
        profile = self.get_profile(name)
        if not profile or not self.can_export_data_to(export_path):
            return False

        try:
            export_data = ProfileSerializer.serialize(profile, get_mod_by_id)
        except ValueError as error:
            logger.warning("Cannot export profile %s: %s", name, error)
            return False

        return self._json.save_to_file(export_data, export_path)

    def prepare_profile_import(
        self, import_path: str, current_version="", *,
        installed_mods: Iterable[Mod] = (), case_sensitive: bool = False,
    ) -> ProfileImport:
        data = self._json.load_from_file(import_path)
        profile = ProfileSerializer.deserialize(data)
        name = os.path.splitext(os.path.basename(import_path))[0]
        return self.prepare_profile_candidate(
            profile, name, current_version, installed_mods=installed_mods, case_sensitive=case_sensitive,
        )

    def prepare_profile_candidate(
        self, profile: ModProfile, name: str, current_version="", *,
        installed_mods: Iterable[Mod] = (), case_sensitive: bool = False,
    ) -> ProfileImport:
        installed_by_id = {mod.id: mod for mod in installed_mods}
        game_mismatch = self._profile_game_mismatch(profile)
        replacements = (
            find_profile_replacements(profile, installed_by_id, case_sensitive)
            if installed_by_id and not game_mismatch else {}
        )
        return ProfileImport(
            profile=profile,
            name=name,
            available_name=self.next_profile_name(name),
            can_overwrite=self._read_profile_file(name) is not None,
            game_mismatch=game_mismatch,
            version_mismatch=bool(profile.game_version and current_version and profile.game_version != current_version),
            missing_mods=ProfileSerializer.missing_mods(profile, installed_by_id.keys() | replacements.keys()),
            replacements=replacements,
        )

    def _profile_game_mismatch(self, profile: ModProfile) -> bool:
        return bool(profile.game_id and self._current_game_id and profile.game_id != self._current_game_id)

    def commit_profile_import(
        self, name: str, profile: ModProfile, get_mod_by_id=None, *, overwrite=False, current_version="",
    ) -> Optional[ModProfile]:
        if self._profile_game_mismatch(profile) or (overwrite and self.get_profile(name) is None):
            return None
        candidate = replace(profile, game_version=current_version or profile.game_version)
        return self.save_profile(name, candidate, get_mod_by_id, overwrite=overwrite)

    @staticmethod
    def _get_profile_filename(name: str) -> str:
        safe_name = "".join(c if c.isalnum() or c in (' ', '-', '_') else '_' for c in name)
        return f"{safe_name}.json"

    def get_last_profile_name(self) -> str:
        return self._selected_profile_name

    @property
    def profile_selection_pending(self) -> bool:
        return self._selected_profile_name != self.game_settings.get("last_profile", "")

    def set_last_profile(self, name: str) -> bool:
        """Select a profile for this session and report whether it was remembered."""
        self._selected_profile_name = name
        return self.save_profile_selection()

    def save_profile_selection(self) -> bool:
        """Remember the active session's selection for the next launch."""
        if not self.profile_selection_pending:
            return True
        return self.update_game_settings({"last_profile": self._selected_profile_name})

    def restore_last_profile_with_fallback(self) -> Optional[Tuple[str, ModProfile]]:
        if not self._profiles:
            self.set_last_profile("")
            return None

        last_profile_name = self.get_last_profile_name()
        profile = self.get_profile(last_profile_name)
        if profile is not None:
            return last_profile_name, profile

        first_profile_name, entry = next(iter(self._profiles.items()))
        self.set_last_profile(first_profile_name)
        return first_profile_name, entry.profile

    def save_mod_metadata(self, metadata: dict):
        if not self._game_metadata_path:
            return False
        return self._json.save_to_file(metadata, self._game_metadata_path)

    def load_mod_metadata(self) -> dict:
        if not self._game_metadata_path:
            return {}
        metadata = self._json.load_from_file(self._game_metadata_path, default={})
        if not isinstance(metadata, dict):
            logger.warning("Expected a JSON object in %s", self._game_metadata_path)
            return {}
        valid = {mod_id: fields for mod_id, entry in metadata.items()
                 if (fields := ModCustomMetaSerializer.parse_fields(entry)) is not None}
        if len(valid) != len(metadata):
            logger.warning("Ignored invalid mod metadata entries in %s", self._game_metadata_path)
        return valid

    def export_mod_metadata(self, export_path: str, mods: Iterable[Mod]) -> bool:
        if not self._current_game_id or not self.can_export_data_to(export_path):
            return False
        metadata = {}
        for mod in mods:
            meta_dict = ModCustomMetaSerializer.serialize(mod.custom_meta)
            if any(meta_dict.values()):
                metadata[mod.id] = {
                    **mod.to_reference(),
                    **meta_dict
                }

        game_info = self._game_adapter.get_game_info() if self._game_adapter is not None else None
        game_name = game_info.default_name if game_info is not None else ""

        export_data = {
            "version": self.EXPORT_VERSION,
            "exported_at": datetime.now().isoformat(),
            "tool": f"{game_name} - Mods Manager" if game_info is not None else self._app_info["tool_name"],
            "game_id": self._current_game_id,
            "game_name": game_name,
            "type": "mod_metadata",
            "metadata": metadata
        }

        return self._json.save_to_file(export_data, export_path)

    def import_mod_metadata(self, import_path: str) -> Optional[dict]:
        data = self._json.load_from_file(import_path)
        if (not isinstance(data, dict) or data.get("type") != "mod_metadata"
                or data.get("version") != self.EXPORT_VERSION):
            return None
        if not self._current_game_id or data.get("game_id") != self._current_game_id:
            logger.warning("Mod metadata does not identify the current game: %r", data.get("game_id"))
            return None
        metadata = data.get("metadata")
        if not isinstance(metadata, dict):
            return None
        entries = {}
        for mod_id, entry in metadata.items():
            fields = ModCustomMetaSerializer.parse_fields(entry)
            if fields is None:
                return None
            entries[mod_id] = fields
        return entries

    def create_mod_deleter(self) -> Callable[[Mod], bool]:
        paths = self.get_game_paths()
        return lambda mod: self._delete_mod_at_paths(mod, paths)

    def _delete_mod_at_paths(self, mod: Mod, paths: GamePaths) -> bool:
        if (not isinstance(mod, Mod) or not mod.path or mod.mod_type in (ModType.CORE, ModType.DLC)
                or getattr(mod.source, "type", None) not in ("local", "workshop")):
            return False
        try:
            target = Path(mod.path)
            if not target.is_absolute() or FileUtils.is_link(target):
                return False
            target = Path(os.path.abspath(target))
            if target.resolve(strict=True) != target:
                return False

            protected = (Path(self.game_data_dir).parent, self.config_dir, self.game_data_dir,
                         Path.home(), paths.game_dir_path, paths.game_config_dir_path, paths.default_save_dir_path)
            protected = [Path(path).resolve() for path in protected if path]
            private_data = [Path(path).resolve() for path in
                            (self.config_dir, self.game_data_dir, paths.default_save_dir_path) if path]
            if any(target == path or target in path.parents for path in protected):
                return False
            if any(target.is_relative_to(path) for path in private_data):
                return False

            mod_roots = (paths.local_mod_dir_path, paths.workshop_dir_path)
            for root in mod_roots:
                if not root or not Path(root).is_absolute():
                    continue
                root = Path(os.path.abspath(root))
                if (root not in target.parents or root.resolve(strict=True) != root
                        or any(root == path or root in path.parents for path in protected)):
                    continue
                if target.is_dir() and FileUtils.contains_links(target):
                    return False
                if target.resolve(strict=True) != target:
                    return False
                return FileUtils.move_to_trash(str(target))
        except (OSError, RuntimeError, TypeError, ValueError):
            logger.warning("Could not validate the Mod deletion target", exc_info=True)
        return False

    def get_game_id(self) -> str:
        return self._current_game_id or ""
