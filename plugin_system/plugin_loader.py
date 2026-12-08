"""
插件加载器
加载打包后的插件
支持双插件体系：游戏插件(互斥) + 功能插件(不互斥)
"""

import importlib
import importlib.util
import inspect
import logging
import os
import re
import shutil
import sys
import zipfile
from dataclasses import dataclass
from importlib.machinery import ModuleSpec
from pathlib import Path
from threading import RLock
from typing import Callable, Dict, Iterator, List, Optional, Tuple, TypeVar, cast
from uuid import uuid4

from core.manager_collection import ManagerCollection
from yh_mods_manager_sdk import GameAdapter, GameInfo, PluginConfig, FeaturePlugin, PluginType, PluginEventType, PLUGIN_EXTENSION
from yh_mods_manager_sdk.plugin_packer import manifest_sdk_compatible, read_plugin_manifest
from utils.app_info import get_app_info
from utils.file_utils import FileUtils, get_app_data_dir
from .plugin_diagnostics import PluginDiagnostics
from .plugin_installation import InstallationFailure, PluginInstallation, copy_atomically

logger = logging.getLogger(__name__)
_Plugin = TypeVar("_Plugin", GameAdapter, FeaturePlugin)


def _supports_version(version: str, supported: list[str]) -> bool:
    if not version or not supported:
        return True
    version = version.strip().casefold()
    numeric = re.match(r"[ve]?([0-9]+(?:\.[0-9]+)*)(?=$|[\s(+\-])", version)
    for declaration in supported:
        pattern = declaration.casefold()
        if pattern in ("*", version):
            return True
        if numeric:
            pattern = pattern.removeprefix("v").removeprefix("e")
            if pattern == numeric[1]:
                return True
            if pattern.endswith(".*"):
                prefix = pattern[:-2]
                if numeric[1] == prefix or numeric[1].startswith(prefix + "."):
                    return True
    return False


@dataclass
class PluginInfo:
    """插件信息"""
    plugin_id: str
    plugin_version: str
    plugin_path: str
    config: PluginConfig
    plugin_type: PluginType = PluginType.GAME
    instance: GameAdapter | FeaturePlugin | None = None
    package_name: str = ""
    code_dir: str = ""
    subscribed_events: Tuple[PluginEventType, ...] = ()
    manager_collection: Optional[ManagerCollection] = None
    started: bool = False
    sdk_compatible: bool = True
    installing: bool = False

    @property
    def package_destination(self) -> Path:
        return Path(self.plugin_path.removesuffix(PluginInstallation.PENDING_SUFFIX))

    @property
    def display_name(self) -> str:
        if self.plugin_type == PluginType.GAME and self.config.game_info:
            return str(self.config.game_info.default_name or self.plugin_id)
        return str(self.config.name or self.plugin_id)

    @property
    def game_adapter(self) -> GameAdapter | None:
        if self.plugin_type == PluginType.GAME and isinstance(self.instance, GameAdapter):
            return self.instance
        return None

    @property
    def feature_plugin(self) -> FeaturePlugin | None:
        if self.plugin_type == PluginType.FEATURE and isinstance(self.instance, FeaturePlugin):
            return self.instance
        return None


class PluginLoader:
    """插件加载器
    
    支持双插件体系：
    - 游戏插件(GamePlugin)：互斥，同一时间仅能启用一个
    - 功能插件(FeaturePlugin)：不互斥，可同时启用多个
    """

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True

        self._plugins: dict[str, PluginInfo] = {}
        self._current_plugin_id: str | None = None
        self._game_plugins_dir: str = ""
        self._feature_plugins_dir: str = ""
        self._on_feature_started: Optional[Callable[[str], None]] = None
        self._on_feature_stopping: Optional[Callable[[str], None]] = None
        self._lock = RLock()
        self._disabled_feature_plugins: frozenset[str] = frozenset()
        self._detected_game_versions: dict[str, str] = {}
        self._installation_failures: list[InstallationFailure] = []
        self._removal_failures: list[tuple[str, str]] = []
        self._config_manager = None
        self.diagnostics: PluginDiagnostics | None = None
        self._app_info = get_app_info()

    def initialize(self, plugins_dir: str = None, config_manager=None, *, app_info=None, load_packages=True):
        """初始化插件加载器

        Args:
            plugins_dir: 插件目录，默认为程序所在目录下的plugins文件夹
            config_manager: ConfigManager实例，用于查询配置，避免重复创建
            app_info: 启动时读取的只读应用配置
        """
        if app_info is not None:
            self._app_info = app_info
        if config_manager is not None:
            self._config_manager = config_manager
            self.diagnostics = PluginDiagnostics(config_manager.config_dir)
            self._disabled_feature_plugins = frozenset(config_manager.get_disabled_feature_plugins())

        if plugins_dir is None:
            plugins_parts = self._app_info["app_paths"]["plugins"]
            plugins_dir = os.path.join(get_app_data_dir(), *plugins_parts)
        plugin_dir_names = self._app_info["plugin_dirs"]
        self._game_plugins_dir = os.path.join(plugins_dir, plugin_dir_names["game"])
        self._feature_plugins_dir = os.path.join(plugins_dir, plugin_dir_names["feature"])

        os.makedirs(self._game_plugins_dir, exist_ok=True)
        os.makedirs(self._feature_plugins_dir, exist_ok=True)

        if load_packages:
            self.load_all_plugins()

    @staticmethod
    def package_key(plugin_type: PluginType, path: Path | str) -> str:
        return f"{plugin_type.value}/{Path(path).name}"

    def mark_stage(self, plugin_type: PluginType, path: Path | str, stage: str,
                   status: str, message: str = ""):
        key = self.package_key(plugin_type, path)
        logger.log(logging.WARNING if status == "failed" else logging.INFO,
                   "Plugin %s: %s %s %s", key, stage, status, message)
        if self.diagnostics is not None:
            self.diagnostics.mark(key, stage, status, message)

    def mark_current_scan(self, status: str, message: str = ""):
        info = self.get_current_plugin_info()
        if info is not None:
            self.mark_stage(info.plugin_type, info.plugin_path, "scan", status, message)

    def load_all_plugins(self) -> List[str]:
        """Apply pending removals and load installed and newly staged plugins."""
        self._apply_removals()
        loaded = []
        for plugin_type in (PluginType.GAME, PluginType.FEATURE):
            for installation in self._installations(plugin_type, for_loading=True):
                if plugin_type == PluginType.FEATURE and installation.has_changes:
                    continue
                if self._load_package_with_diagnostics(installation, plugin_type, self._config_directory()):
                    loaded.append(installation.destination.name)
        return loaded

    def _load_package_with_diagnostics(self, installation, plugin_type, config_dir, managers=None):
        path = installation.destination
        self.mark_stage(plugin_type, path, "load", "started")
        try:
            loaded = self._apply_installation(installation, plugin_type, config_dir, managers)
        except (Exception, SystemExit) as error:
            self.mark_stage(plugin_type, path, "load", "failed", self._describe_error(error))
            raise
        self.mark_stage(plugin_type, path, "load", "ok" if loaded else "failed")
        return loaded

    def take_installation_failures(self) -> list[InstallationFailure]:
        failures = self._installation_failures.copy()
        self._installation_failures.clear()
        return failures

    def _config_directory(self) -> str:
        if self._config_manager is not None:
            return self._config_manager.config_dir
        return os.path.join(get_app_data_dir(), *self._app_info["app_paths"]["user_config"])

    def _cache_directory(self) -> Path:
        return Path(get_app_data_dir(), *self._app_info["app_paths"]["plugin_cache"])

    def _load_installed_package(self, path: Path, plugin_type: PluginType) -> bool:
        if not path.is_file():
            return False
        try:
            return self.load_plugin(str(path), plugin_type)
        except (Exception, SystemExit):
            logger.exception("Failed to load %s plugin %s", plugin_type.value, path)
            return False

    def _plugin_dir(self, plugin_type: PluginType) -> str:
        return self._game_plugins_dir if plugin_type == PluginType.GAME else self._feature_plugins_dir

    def _installations(
        self, plugin_type: PluginType, *, for_loading: bool = False,
    ) -> Iterator[PluginInstallation]:
        directory = self._plugin_dir(plugin_type)
        if not os.path.isdir(directory):
            return
        names = set()
        for name in os.listdir(directory):
            name = name.removesuffix(PluginInstallation.PENDING_SUFFIX).removesuffix(PluginInstallation.TRIAL_SUFFIX)
            if name.lower().endswith(PLUGIN_EXTENSION):
                names.add(name)
        skipped = (self._config_manager.get_skipped_plugin_packages()
                   if for_loading and self._config_manager is not None else ())
        for name in sorted(names):
            path = Path(directory, name)
            installation = PluginInstallation(path)
            if for_loading and (self.package_key(plugin_type, path) in skipped or installation.removal_pending):
                continue
            yield installation

    def get_package_inventory(
        self, *, include_pending: bool = True,
    ) -> Iterator[tuple[PluginType, Path, PluginInfo | None]]:
        """List installed packages and, for recovery, unfinished first installations."""
        for plugin_type in (PluginType.GAME, PluginType.FEATURE):
            for installation in self._installations(plugin_type):
                package = installation.installed_package
                if not package.is_file():
                    if not include_pending:
                        continue
                    package = installation.pending if installation.pending.is_file() else installation.destination
                yield plugin_type, installation.destination, self._try_inspect_package(package, plugin_type)

    @staticmethod
    def _make_plugin_info(manifest: dict, path: str) -> PluginInfo:
        from core.serializers import PluginConfigSerializer

        config = PluginConfigSerializer.deserialize(manifest)
        plugin_type = PluginType(manifest["plugin_type"])
        return PluginInfo(
            plugin_id=config.plugin_id,
            plugin_version=config.plugin_version,
            plugin_path=path,
            config=config,
            plugin_type=plugin_type,
            sdk_compatible=manifest_sdk_compatible(manifest),
        )

    def _inspect_package(self, path: str, plugin_type: PluginType | None = None, *,
                         require_sdk: bool = False) -> PluginInfo:
        with zipfile.ZipFile(path) as archive:
            manifest = read_plugin_manifest(archive, plugin_type, require_sdk=require_sdk)
        return self._make_plugin_info(manifest, path)

    def _try_inspect_package(self, path: Path, plugin_type: PluginType) -> PluginInfo | None:
        if path.is_file():
            try:
                return self._inspect_package(str(path), plugin_type)
            except (OSError, ValueError, AttributeError, TypeError, RuntimeError, zipfile.BadZipFile):
                pass
        return None

    def get_installed_plugins(self, plugin_type: PluginType) -> dict[str, PluginInfo]:
        installed = {}
        for installation in self._installations(plugin_type):
            info = self._try_inspect_package(installation.installed_package, plugin_type)
            if info is not None:
                info.plugin_path = str(installation.destination)
                installed[info.plugin_id.casefold()] = info
        return installed

    def get_pending_plugins(self, plugin_type: PluginType) -> dict[str, PluginInfo]:
        pending = {}
        for installation in self._installations(plugin_type):
            info = self._try_inspect_package(installation.pending, plugin_type)
            if info is not None:
                pending[info.plugin_id.casefold()] = info
        return pending

    def install_plugin(self, path: str, confirm: Callable[[PluginInfo, bool], bool]) -> bool:
        """Validate and stage a package without changing the installed package."""
        info = self._inspect_package(path, require_sdk=True)
        directory = Path(self._plugin_dir(info.plugin_type))
        directory.mkdir(parents=True, exist_ok=True)
        key = info.plugin_id.casefold()
        installed = self.get_installed_plugins(info.plugin_type).get(key)
        pending = self.get_pending_plugins(info.plugin_type).get(key)
        if installed is not None:
            destination = installed.package_destination
        elif pending is not None:
            destination = pending.package_destination
        else:
            destination = directory / (info.plugin_id + PLUGIN_EXTENSION)
        installation = PluginInstallation(destination)
        if not installation.lock.tryLock(0):
            raise OSError(f"Plugin installation is busy: {destination.name}")
        try:
            if installation.removal_pending:
                raise OSError(f"Plugin is scheduled for removal: {destination.name}")
            if installation.trial.exists():
                raise OSError(f"Plugin installation is awaiting recovery: {destination.name}")
            if destination.exists():
                current = self._inspect_package(str(destination), info.plugin_type)
                if current.plugin_id.casefold() != info.plugin_id.casefold():
                    raise FileExistsError(destination)

            def validate(staged: Path) -> bool:
                candidate = self._inspect_package(str(staged), info.plugin_type, require_sdk=True)
                if candidate.plugin_id != info.plugin_id:
                    raise ValueError("Plugin ID changed while copying the package")
                if not confirm(candidate, destination.exists() or installation.pending.exists()):
                    return False
                self._validate_install_archive(staged, candidate.plugin_type)
                return True

            return copy_atomically(Path(path), installation.pending, validate=validate)
        finally:
            installation.lock.unlock()

    def is_plugin_removal_pending(self, info: PluginInfo) -> bool:
        return PluginInstallation(info.package_destination).removal_pending

    def get_plugin_config_id(self, info: PluginInfo) -> str | None:
        loaded = self._plugins.get(info.plugin_id)
        if loaded is not None and Path(loaded.plugin_path) == Path(info.plugin_path):
            if (feature := loaded.feature_plugin) is not None:
                return feature.PLUGIN_ID or None
            if (adapter := loaded.game_adapter) is not None and isinstance(game_info := adapter.get_game_info(), GameInfo):
                return game_info.game_id or None
        if info.plugin_type == PluginType.GAME:
            game_info = info.config.game_info
            return (game_info.game_id or None) if game_info is not None else None
        return info.plugin_id

    def _removal_config_path(self, plugin_type: PluginType, config_id: str) -> Path:
        if plugin_type == PluginType.GAME:
            config = self._config_manager
            if config is None:
                raise OSError("Game configuration directory is unavailable")
            return config.get_game_data_directory(config_id)
        config_dir = self._config_directory()
        path = PluginInstallation.config_path(config_dir, config_id)
        if path is None:
            raise ValueError("Invalid plugin configuration ID")
        FileUtils.require_local_paths(config_dir, (path,))
        return path

    def _check_shared_config(self, plugin_type: PluginType, destination: Path, config_id: str) -> None:
        for other in self._installations(plugin_type):
            if other.destination == destination:
                continue
            for package in (other.installed_package, other.pending):
                if (info := self._try_inspect_package(package, plugin_type)) is not None:
                    other_id = self.get_plugin_config_id(info)
                    if isinstance(other_id, str) and other_id.casefold() == config_id.casefold():
                        raise ValueError(f"Plugin configuration is shared with {info.display_name}")

    def stage_plugin_removal(self, info: PluginInfo, *, delete_config: bool) -> None:
        """Schedule removal before plugins are loaded on the next launch."""
        installation = PluginInstallation(info.package_destination)
        destination = installation.destination
        directory = Path(self._plugin_dir(info.plugin_type))
        if destination.parent != directory or destination.suffix.lower() != PLUGIN_EXTENSION:
            raise ValueError(f"Invalid plugin package path: {destination}")
        with installation.removal_lock():
            if installation.removal_pending:
                return
            package = Path(info.plugin_path)
            if self._inspect_package(str(package), info.plugin_type).plugin_id != info.plugin_id:
                raise ValueError(f"Plugin package changed: {package.name}")
            config_id = self.get_plugin_config_id(info) if delete_config else None
            if config_id is not None:
                self._removal_config_path(info.plugin_type, config_id)
                self._check_shared_config(info.plugin_type, destination, config_id)
            installation.queue_removal(info.plugin_id, config_id)

    def _apply_removals(self) -> None:
        suffix = PluginInstallation.REMOVAL_SUFFIX
        for plugin_type in (PluginType.GAME, PluginType.FEATURE):
            directory = self._plugin_dir(plugin_type)
            if not directory:
                continue
            for marker in sorted(Path(directory).glob(f"*{suffix}")):
                destination = marker.with_name(marker.name.removesuffix(suffix))
                if destination.suffix.lower() != PLUGIN_EXTENSION:
                    continue
                try:
                    self._apply_removal(PluginInstallation(destination), plugin_type)
                except (OSError, ValueError, RuntimeError) as error:
                    logger.exception("Failed to remove plugin package %s", destination)
                    self._removal_failures.append((destination.name, str(error)))

    def _apply_removal(self, installation: PluginInstallation, plugin_type: PluginType) -> None:
        destination = installation.destination
        with installation.removal_lock():
            if any(Path(info.plugin_path) == destination for info in self._plugins.values()):
                raise OSError(f"Plugin package is in use: {destination.name}")
            plugin_id, config_id = installation.read_removal()
            paths = [path for path in (installation.pending, destination) if path.exists()]
            for package in paths:
                if not package.is_file():
                    raise OSError(f"Expected a plugin package file: {package.name}")
                info = self._try_inspect_package(package, plugin_type)
                if info is not None and info.plugin_id.casefold() != plugin_id.casefold():
                    raise ValueError(f"Plugin package changed: {package.name}")
            if config_id is not None and (config := self._removal_config_path(plugin_type, config_id)).exists():
                self._check_shared_config(plugin_type, destination, config_id)
                if plugin_type == PluginType.GAME and (not config.is_dir() or FileUtils.contains_links(config)):
                    raise OSError(f"Invalid or redirected game data directory: {config}")
                if plugin_type == PluginType.FEATURE and not config.is_file():
                    raise OSError(f"Expected a plugin configuration file: {config}")
                paths.insert(0, config)
            for path in paths:
                if not FileUtils.move_to_trash(str(path)):
                    raise OSError(f"Could not move to the recycle bin: {path}")
            if self._config_manager is not None:
                skipped = self._config_manager.get_skipped_plugin_packages()
                key = self.package_key(plugin_type, destination)
                if key in skipped and not self._config_manager.set_skipped_plugin_packages(skipped - {key}):
                    raise OSError(f"Could not update recovery settings for {destination.name}")
            installation.removal.unlink()

    def take_removal_failures(self) -> list[tuple[str, str]]:
        failures = self._removal_failures.copy()
        self._removal_failures.clear()
        return failures

    @staticmethod
    def _validate_install_archive(path: Path, plugin_type: PluginType) -> None:
        with zipfile.ZipFile(path) as archive:
            read_plugin_manifest(archive, plugin_type)
            bad_member = archive.testzip()
            if bad_member is not None:
                raise zipfile.BadZipFile(f"Invalid checksum for {bad_member}")
            for member in archive.namelist():
                if member.lower().endswith(".py") and not member.endswith("/"):
                    compile(archive.read(member), member, "exec", dont_inherit=True)

    def _apply_installation(self, installation: PluginInstallation, plugin_type: PluginType, config_dir: str,
                            managers: ManagerCollection | None = None) -> bool:
        path = installation.destination
        if not installation.lock.tryLock(0):
            logger.warning("Plugin installation is in use: %s", path)
            return False
        try:
            if plugin_type == PluginType.FEATURE and managers is None and installation.has_changes:
                return False
            if installation.trial.exists():
                if not self._rollback_installation(installation, config_dir, interrupted=True):
                    return False
            if installation.pending.exists():
                plugin_id = None
                try:
                    info = self._inspect_package(str(installation.pending), plugin_type)
                    plugin_id = info.plugin_id
                    loaded = self._plugins.get(plugin_id)
                    if loaded is not None and loaded.plugin_path == str(path):
                        return True
                    if loaded is not None:
                        raise ValueError(f"Plugin ID is already in use: {plugin_id}")
                    if plugin_type == PluginType.FEATURE and not self.is_feature_plugin_enabled(plugin_id):
                        return self._load_installed_package(path, plugin_type)

                    installation.begin()
                    if plugin_type == PluginType.FEATURE:
                        installation.back_up_config(config_dir, plugin_id)
                    if not self.load_plugin(str(path), plugin_type, installation=installation):
                        raise RuntimeError("Plugin loader rejected the package")
                    info = self._plugins[plugin_id]
                    if (adapter := info.game_adapter) is not None:
                        game_info = adapter.get_game_info()
                        if (not isinstance(game_info, GameInfo) or not isinstance(game_info.game_id, str)
                                or not game_info.game_id.strip()):
                            raise ValueError("Game plugin did not provide a game ID")
                        if not isinstance(game_info.default_name, str):
                            raise ValueError("Game plugin did not provide a valid game name")
                        dict(adapter.get_default_settings() or {})
                    elif (feature := info.feature_plugin) is not None:
                        installation.back_up_config(config_dir, feature.PLUGIN_ID)
                        self._start_feature_plugin(info, feature, managers, config_dir)
                        if self._on_feature_started is not None:
                            self._on_feature_started(plugin_id)
                    installation.finish()
                    info.installing = False
                    return True
                except (Exception, SystemExit) as error:
                    loaded = self._plugins.get(plugin_id)
                    if loaded is not None and loaded.installing and loaded.plugin_path == str(path):
                        try:
                            self.unload_plugin(plugin_id)
                        except (Exception, SystemExit):
                            logger.exception("Failed to unload rejected plugin %s", plugin_id)
                    if not self._rollback_installation(installation, config_dir, reason=self._describe_error(error)):
                        return False
            return self._load_installed_package(path, plugin_type)
        finally:
            installation.lock.unlock()

    @staticmethod
    def _describe_error(error: BaseException) -> str:
        return f"{type(error).__name__}: {error}"

    def _rollback_installation(self, installation: PluginInstallation, config_dir: str, *, reason: str = "",
                               interrupted: bool = False) -> bool:
        rollback_error = ""
        try:
            installation.rollback(config_dir, self._cache_directory())
        except Exception as error:
            rollback_error = self._describe_error(error)
            logger.exception("Could not restore plugin package %s", installation.destination)
        logger.warning("Plugin installation failed for %s: %s", installation.destination, reason or "interrupted")
        self._installation_failures.append(InstallationFailure(installation.destination.name, reason,
                                                               interrupted, rollback_error))
        return not rollback_error

    def get_current_plugin_info(self) -> Optional[PluginInfo]:
        if self._current_plugin_id is not None:
            return self._plugins.get(self._current_plugin_id)
        return None

    def set_detected_game_version(self, plugin_id: str, version: str):
        self._detected_game_versions[plugin_id] = version.strip() if isinstance(version, str) else ""

    def get_version_mismatches(self, info: PluginInfo) -> list[tuple[str, str, str]]:
        app_version = self._app_info["current_version"]
        game_version = self._detected_game_versions.get(info.plugin_id, "")
        versions = [("app", app_version, info.config.supported_app_versions)]
        if info.plugin_type == PluginType.GAME:
            versions.append(("game", game_version, info.config.supported_game_versions))
        return [(kind, version, ", ".join(supported)) for kind, version, supported in versions
                if not _supports_version(version, supported)]

    def load_plugin(self, plugin_path: str, plugin_type: PluginType = PluginType.GAME, *,
                    installation: PluginInstallation | None = None) -> bool:
        """Validate and instantiate a candidate before replacing any loaded code."""
        with self._lock, zipfile.ZipFile(plugin_path, "r") as archive:
            manifest = read_plugin_manifest(archive, plugin_type)
            plugin_id = manifest["plugin_id"]
            previous = self._plugins.get(plugin_id)
            if previous is not None:
                if previous.plugin_type != plugin_type:
                    raise ValueError(f"Plugin ID is already in use: {plugin_id}")
                if previous.started or plugin_id == self._current_plugin_id:
                    raise ValueError(f"Restart the application to replace active plugin {plugin_id}")

            package_name = f"_yh_plugin_{uuid4().hex}"
            cache = self._cache_directory()
            code_dir = str(cache / package_name)
            FileUtils.require_local_paths(get_app_data_dir(), (cache, code_dir))
            info = self._make_plugin_info(manifest, plugin_path)
            info.package_name = package_name
            info.code_dir = code_dir
            info.installing = installation is not None

            if installation is not None:
                installation.record_code(package_name)
            os.makedirs(code_dir)
            try:
                archive.extractall(code_dir)
                if plugin_type == PluginType.GAME:
                    adapter_class = self._load_plugin_class(info, manifest["entry_point"], GameAdapter)
                    info.instance = adapter_class(info.config)
                    expected_type = GameAdapter
                else:
                    feature_class = self._load_plugin_class(info, manifest["entry_point"], FeaturePlugin)
                    info.instance = feature_class()
                    expected_type = FeaturePlugin
                if not isinstance(info.instance, expected_type):
                    raise TypeError(f"{plugin_id} did not construct a {expected_type.__name__} instance")
            except BaseException:
                self._release_code(info)
                raise

            if previous is not None:
                self.unload_plugin(plugin_id)
            self._plugins[plugin_id] = info
            i18n_dir = os.path.join(code_dir, "i18n")
            if os.path.isdir(i18n_dir):
                try:
                    from ui.i18n import get_i18n
                    get_i18n().load_plugin_translations(plugin_id, i18n_dir)
                except Exception:
                    logger.exception("Failed to load translations for %s", plugin_id)
            return True

    @staticmethod
    def _load_plugin_class(info: PluginInfo, entry_point: str, base_class: type[_Plugin]) -> type[_Plugin]:
        init_file = os.path.join(info.code_dir, "__init__.py")
        if os.path.isfile(init_file):
            spec = importlib.util.spec_from_file_location(
                info.package_name, init_file, submodule_search_locations=[info.code_dir]
            )
        else:
            spec = ModuleSpec(info.package_name, loader=None, is_package=True)
            spec.submodule_search_locations.append(info.code_dir)

        package = importlib.util.module_from_spec(spec)
        sys.modules[info.package_name] = package
        if spec.loader is not None:
            spec.loader.exec_module(package)

        module = importlib.import_module(f"{info.package_name}.{entry_point}")
        candidates = {
            obj for obj in vars(module).values()
            if isinstance(obj, type) and obj is not base_class
            and issubclass(obj, base_class) and not inspect.isabstract(obj)
        }
        local_candidates = {obj for obj in candidates if obj.__module__ == module.__name__}
        candidates = local_candidates or candidates
        if len(candidates) != 1:
            raise ValueError(f"{info.plugin_id} must expose exactly one concrete {base_class.__name__}")
        return cast(type[_Plugin], candidates.pop())

    def _release_code(self, info: PluginInfo) -> None:
        prefix = f"{info.package_name}."
        for name in list(sys.modules):
            if name == info.package_name or name.startswith(prefix):
                sys.modules.pop(name, None)
        cache = self._cache_directory()
        try:
            if not re.fullmatch(r"_yh_plugin_[0-9a-f]{32}", info.package_name):
                raise ValueError("Invalid plugin cache folder name")
            code_dir = Path(info.code_dir)
            if code_dir != cache / info.package_name:
                raise ValueError("Plugin code is not in its assigned cache folder")
            FileUtils.require_local_paths(get_app_data_dir(), (cache, code_dir))
        except (OSError, RuntimeError, TypeError, ValueError):
            logger.warning("Skipping cleanup of an invalid plugin code directory", exc_info=True)
            return
        shutil.rmtree(code_dir, ignore_errors=True)

    @staticmethod
    def _notify(callback, plugin_id: str) -> None:
        if callback is not None:
            try:
                callback(plugin_id)
            except (Exception, SystemExit):
                logger.exception("Plugin lifecycle callback failed for %s", plugin_id)

    def unload_plugin(self, plugin_id: str) -> bool:
        with self._lock:
            if plugin_id == self._current_plugin_id:
                raise ValueError(f"Restart the application to unload active game plugin {plugin_id}")
            info = self._plugins.pop(plugin_id, None)
            if info is None:
                return False

            adapter, feature = info.game_adapter, info.feature_plugin
            info.instance = None
            if adapter is not None:
                try:
                    adapter.on_shutdown()
                except (Exception, SystemExit):
                    logger.exception("Failed to shut down %s", plugin_id)
            elif feature is not None:
                self._stop_feature_plugin(info, feature)

            if os.path.isdir(os.path.join(info.code_dir, "i18n")):
                try:
                    from ui.i18n import get_i18n
                    get_i18n().unload_plugin_translations(plugin_id)
                except Exception:
                    logger.exception("Failed to unload translations for %s", plugin_id)
            self._release_code(info)
            return True

    def reload_plugin(self, plugin_id: str) -> bool:
        with self._lock:
            info = self._plugins.get(plugin_id)
            return info is not None and self.load_plugin(info.plugin_path, info.plugin_type)

    def get_adapter(self, plugin_id: str = None) -> Optional[GameAdapter]:
        """获取游戏适配器"""
        info = self._plugins.get(plugin_id) if plugin_id else self.get_current_plugin_info()
        return info.game_adapter if info is not None else None

    def get_available_game_plugins(self) -> List[str]:
        """获取所有可用的游戏插件ID"""
        return [pid for pid, info in self._plugins.items() if info.plugin_type == PluginType.GAME]

    def get_plugin_info(self, plugin_id: str) -> Optional[PluginInfo]:
        """获取插件信息"""
        return self._plugins.get(plugin_id)

    def get_game_plugins_dir(self) -> str:
        """获取游戏插件目录"""
        return self._game_plugins_dir

    def get_feature_plugins_dir(self) -> str:
        """获取功能插件目录"""
        return self._feature_plugins_dir

    def get_feature_plugin(self, plugin_id: str) -> Optional[FeaturePlugin]:
        """获取功能插件实例"""
        info = self._plugins.get(plugin_id)
        return info.feature_plugin if info is not None else None

    def _loaded_features(self) -> Iterator[tuple[PluginInfo, FeaturePlugin]]:
        for info in tuple(self._plugins.values()):
            if (feature := info.feature_plugin) is not None:
                yield info, feature

    def get_available_feature_plugins(self) -> Dict[str, FeaturePlugin]:
        """获取所有已启用的功能插件实例
        
        只返回未被禁用的功能插件
        """
        return {
            info.plugin_id: plugin
            for info, plugin in self._loaded_features()
            if info.started and self.is_feature_plugin_enabled(info.plugin_id)
        }

    def set_current_plugin(self, plugin_id: str, *, prepare: Callable[[GameAdapter], None] | None = None) -> bool:
        """准备候选适配器并设置当前游戏插件，期间暂停插件装卸。"""
        with self._lock:
            info = self._plugins.get(plugin_id)
            if info is None or (adapter := info.game_adapter) is None:
                return False
            if prepare is not None:
                self.mark_stage(info.plugin_type, info.plugin_path, "initialize", "started")
                try:
                    prepare(adapter)
                except (Exception, SystemExit) as error:
                    self.mark_stage(info.plugin_type, info.plugin_path, "initialize", "failed", self._describe_error(error))
                    raise
                self.mark_stage(info.plugin_type, info.plugin_path, "initialize", "ok")
            self._current_plugin_id = plugin_id
            return True

    def get_current_adapter(self) -> Optional[GameAdapter]:
        """获取当前游戏适配器"""
        return self.get_adapter()

    def initialize_feature_plugins(self, manager_collection: "ManagerCollection", config_dir: str = None) -> Dict[
        str, Tuple[bool, str]]:
        """初始化所有功能插件
        
        遵循生命周期：
        1. on_pre_initialize() - 预初始化
        2. load_config() - 加载配置
        3. on_initialize() - 初始化
        4. 订阅事件
        5. on_startup_complete() - 启动完成
        
        Args:
            manager_collection: 管理者集合
            config_dir: 配置目录路径
        
        Returns:
            Dict[plugin_id, (success, error_message)]
        """
        results = {}
        if not config_dir:
            config_dir = self._config_directory()

        for installation in self._installations(PluginType.FEATURE, for_loading=True):
            if installation.has_changes:
                self._load_package_with_diagnostics(installation, PluginType.FEATURE, config_dir, manager_collection)

        for info, feature_plugin in self._loaded_features():
            plugin_id = info.plugin_id
            if not self.is_feature_plugin_enabled(plugin_id):
                results[plugin_id] = (True, "disabled")
                logger.info(f"Feature plugin {plugin_id} is disabled, skipping initialization")
                continue

            if info.started:
                results[plugin_id] = (True, "")
                continue
            result = self._start_feature_plugin(info, feature_plugin, manager_collection, config_dir)
            results[plugin_id] = result
            if result[0]:
                self._notify(self._on_feature_started, plugin_id)
        return results

    def _start_feature_plugin(self, info: PluginInfo, feature: FeaturePlugin, managers: ManagerCollection,
                              config_dir: str) -> tuple[bool, str]:
        from yh_mods_manager_sdk import get_event_bus

        info.manager_collection = managers
        context = {"plugin_dir": info.plugin_path, "config_dir": config_dir}
        self.mark_stage(info.plugin_type, info.plugin_path, "initialize", "started")
        try:
            success, error = feature.on_pre_initialize(context)
            if not success:
                raise RuntimeError(f"on_pre_initialize: {error}")

            loaded_config = feature.load_config(config_dir)
            if info.installing and not loaded_config:
                config_path = PluginInstallation.config_path(config_dir, feature.PLUGIN_ID)
                if config_path is not None and config_path.exists():
                    raise RuntimeError(f"Could not load plugin configuration: {config_path.name}")
            for key, value in feature.get_default_config().items():
                if feature.get_config(key) is None:
                    feature.set_config(key, value)

            success, error = feature.on_initialize(managers)
            if not success:
                raise RuntimeError(f"on_initialize: {error}")

            event_bus = get_event_bus()
            info.subscribed_events = tuple(dict.fromkeys(feature.get_subscribed_events()))
            for event_type in info.subscribed_events:
                event_bus.subscribe(event_type, feature.on_event)

            feature.on_startup_complete(context)
            info.started = True
            self.mark_stage(info.plugin_type, info.plugin_path, "initialize", "ok")
            return True, ""
        except (Exception, SystemExit) as error:
            self.mark_stage(info.plugin_type, info.plugin_path, "initialize", "failed", self._describe_error(error))
            self._stop_feature_plugin(info, feature)
            logger.exception("Failed to initialize feature plugin %s", info.plugin_id)
            if info.installing:
                raise
            return False, self._describe_error(error)

    def is_feature_plugin_enabled(self, plugin_id: str) -> bool:
        """检查功能插件是否在本次启动中启用。"""
        return plugin_id not in self._disabled_feature_plugins

    def bind_feature_ui(self, on_started: Callable[[str], None], on_stopping: Callable[[str], None]) -> None:
        self._on_feature_started = on_started
        self._on_feature_stopping = on_stopping
        for plugin_id in self.get_available_feature_plugins():
            self._notify(on_started, plugin_id)

    def shutdown_feature_plugins(self) -> None:
        """关闭所有功能插件"""
        for info, feature_plugin in self._loaded_features():
            self._stop_feature_plugin(info, feature_plugin)

    def _stop_feature_plugin(self, info: PluginInfo, feature_plugin: FeaturePlugin) -> None:
        from yh_mods_manager_sdk import get_event_bus

        if info.manager_collection is None:
            return
        managers = info.manager_collection
        rule_owner = feature_plugin.PLUGIN_ID
        if info.started:
            self._notify(self._on_feature_stopping, info.plugin_id)
        event_bus = get_event_bus()
        for event_type in info.subscribed_events:
            event_bus.unsubscribe(event_type, feature_plugin.on_event)
        info.subscribed_events = ()
        try:
            if info.started:
                feature_plugin.save_config()
        except (Exception, SystemExit):
            logger.exception("Failed to save configuration for %s", info.plugin_id)
        try:
            feature_plugin.on_shutdown()
        except (Exception, SystemExit):
            logger.exception("Failed to shut down %s", info.plugin_id)

        info.started = False
        info.manager_collection = None
        highlight_manager = managers.get_highlight_rule_manager()
        removed_highlights = highlight_manager.unregister_plugin_rules(rule_owner) if highlight_manager else 0
        filter_manager = managers.get_mod_filter_manager()
        if filter_manager:
            filter_manager.unregister_plugin_filters(rule_owner)
        if removed_highlights:
            event_bus.publish(PluginEventType.MOD_HIGHLIGHT_RULES_CHANGED, {"plugin_id": rule_owner})

    def cleanup(self):
        """清理临时文件"""
        with self._lock:
            self._current_plugin_id = None
            for plugin_id in list(self._plugins):
                self.unload_plugin(plugin_id)
            self._detected_game_versions.clear()
            self._on_feature_started = None
            self._on_feature_stopping = None


def get_plugin_loader() -> PluginLoader:
    """获取插件加载器单例"""
    return PluginLoader()
