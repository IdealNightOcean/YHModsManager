"""
Mod管理器模块
负责Mod的数据管理：状态存储、元数据持久化、配置文件操作
业务逻辑（依赖验证、拓扑排序）委托给ModService处理

设计原则：
- Mod实例统一存储于此，避免双重存储
- 解析器仅负责解析，不负责存储
- 提供快速ID查找能力
"""

import logging
import os
import stat
from collections import defaultdict
from collections.abc import Callable, Generator, Iterable, Sequence
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import List, Set, Dict, Optional, Tuple

from yh_mods_manager_sdk import Mod, ModCustomMeta, ModProfile
from yh_mods_manager_sdk.enum_types import ModIssueStatus
from .config_manager import ConfigManager
from .dependency_resolver import DependencyResolver
from .id_comparer import IdComparer
from .mod_copy import copy_mapping_batches
from .mod_types import ModOperationResult
from .serializers import ModCustomMetaSerializer

logger = logging.getLogger(__name__)


class ModManager:
    """Mod管理器 - 负责Mod的数据管理
    
    职责：
    1. Mod实例的统一存储（唯一存储点）
    2. Mod状态存储（启用/禁用列表）
    3. 元数据持久化（标签、颜色、备注）
    4. 配置文件操作（导入/导出配置）
    5. 依赖关系映射（数据层面）
    6. ID比较工具管理
    
    不负责：
    - 依赖验证逻辑（由ModService处理）
    - 拓扑排序（由ModService处理）
    - 加载顺序验证（由ModService处理）
    """

    def __init__(self, config_manager: ConfigManager):
        self._config_manager = config_manager
        self._id_comparer: Optional[IdComparer] = None
        self._resolver: Optional[DependencyResolver] = None

        self._mod_map: Dict[str, Mod] = {}
        self._enabled_mod_ids: Set[str] = set()
        self._enabled_mod_order: tuple[str, ...] = ()
        self._disabled_mod_order: tuple[str, ...] = ()
        self._game_version: str = ""

        self._metadata: Dict[str, dict] | None = None
        self._metadata_dirty: bool = False
        self._content_revision = 0

    @property
    def all_mods(self) -> List[Mod]:
        return list(self._mod_map.values())

    @property
    def mod_count(self) -> int:
        return len(self._mod_map)

    @property
    def enabled_count(self) -> int:
        return len(self._enabled_mod_ids)

    @property
    def is_metadata_dirty(self) -> bool:
        return self._metadata_dirty

    @property
    def enabled_mod_ids(self) -> Set[str]:
        return self._enabled_mod_ids.copy()

    @property
    def enabled_mod_order(self) -> List[str]:
        return list(self._enabled_mod_order)

    @property
    def disabled_mod_order(self) -> List[str]:
        return list(self._disabled_mod_order)

    def order_snapshot(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        return self._enabled_mod_order, self._disabled_mod_order

    @property
    def content_revision(self) -> int:
        return self._content_revision

    def mark_content_changed(self):
        self._content_revision += 1

    def detached_catalog_batches(self, check_current: Callable[[], None]) -> Generator[None, None, dict[str, Mod]]:
        return copy_mapping_batches(self._mod_map, check_current)

    @property
    def resolver(self) -> Optional[DependencyResolver]:
        return self._resolver

    @property
    def id_comparer(self) -> Optional[IdComparer]:
        return self._id_comparer

    @property
    def game_version(self) -> str:
        return self._game_version

    def set_game_version(self, version: str):
        self._game_version = version

    def get_mod_by_id(self, mod_id: str) -> Optional[Mod]:
        """根据ID获取Mod实例（统一入口）"""
        return self._mod_map.get(mod_id)

    def set_mods(self, mods: List[Mod], case_sensitive: bool = False, *, enabled_order: Iterable[str] | None = None):
        """设置Mod列表，构建索引"""
        mod_map = {mod.id: mod for mod in mods}
        all_mods = list(mod_map.values())
        comparer, resolver = self._build_catalog_index(all_mods, case_sensitive)
        metadata = self._metadata if self._metadata_dirty else dict(self._config_manager.load_mod_metadata())
        for mod in all_mods:
            if mod.id in metadata:
                mod.update_custom_metadata(metadata[mod.id])
        requested = self._enabled_mod_order if enabled_order is None else enabled_order
        order = tuple(mod_id for mod_id in dict.fromkeys(requested) if mod_id in mod_map)
        enabled_ids = set(order)
        disabled_order = self._sort_disabled_mods(all_mods, enabled_ids)

        if enabled_order is not None:
            for mod_id in enabled_ids - self._enabled_mod_ids:
                mod_map[mod_id].clear_issues()
        self._update_mod_membership(all_mods, enabled_ids, reset_disabled_issues=True)
        self._mod_map = mod_map
        self._id_comparer = comparer
        self._resolver = resolver
        self._metadata = metadata
        self._enabled_mod_order = order
        self._enabled_mod_ids = enabled_ids
        self._disabled_mod_order = disabled_order

    @staticmethod
    def _build_catalog_index(mods: list[Mod], case_sensitive: bool) -> tuple[IdComparer, DependencyResolver]:
        comparer = IdComparer(case_sensitive=case_sensitive)
        comparer.build_from_mods(mods)
        return comparer, DependencyResolver(mods, comparer)

    def save_metadata(self):
        if not self._metadata_dirty:
            return True
        success = self._config_manager.save_mod_metadata(self._metadata)
        if success:
            self._metadata_dirty = False
        return success

    def update_mod_metadata(self, mod: Mod):
        if self._update_metadata(mod.id, mod.custom_meta):
            self.mark_content_changed()

    @staticmethod
    def _page_item_key(page_id: str, item_id: str) -> str:
        return f"page-item:{len(page_id)}:{page_id}:{item_id}"

    def get_page_item_metadata(self, page_id: str, item_id: str) -> ModCustomMeta:
        metadata = ModCustomMeta()
        metadata.update_from_data(self._metadata_entries().get(self._page_item_key(page_id, item_id), {}))
        return metadata

    def update_page_item_metadata(self, page_id: str, item: Mod):
        self._update_metadata(self._page_item_key(page_id, item.id), item.custom_meta)

    def _metadata_entries(self) -> dict[str, dict]:
        if self._metadata is None:
            self._metadata = dict(self._config_manager.load_mod_metadata())
        return self._metadata

    @staticmethod
    def _store_metadata_entry(entries: dict[str, dict], key: str, data: dict) -> bool:
        entry = data if any(data.values()) else None
        if entries.get(key) == entry:
            return False
        if entry is None:
            del entries[key]
        else:
            entries[key] = entry
        return True

    def _update_metadata(self, key: str, metadata: ModCustomMeta) -> bool:
        changed = self._store_metadata_entry(
            self._metadata_entries(), key, ModCustomMetaSerializer.serialize(metadata),
        )
        if changed:
            self._metadata_dirty = True
        return changed

    def enable_mods(self, mod_ids: Iterable[str], insert_pos: int = -1) -> ModOperationResult:
        return self._place_mods(mod_ids, True, insert_pos)

    def disable_mods(self, mod_ids: List[str], insert_pos: int = -1) -> ModOperationResult:
        return self._place_mods(mod_ids, False, insert_pos)

    def _place_mods(self, mod_ids: Iterable[str], enabled: bool, insert_pos: int) -> ModOperationResult:
        affected = list(dict.fromkeys(mod_id for mod_id in mod_ids if mod_id in self._mod_map))
        if not affected:
            return ModOperationResult(True)
        affected_ids = set(affected)
        original = self._enabled_mod_order if enabled else self._disabled_mod_order
        target = [mod_id for mod_id in original if mod_id not in affected_ids]
        position = len(target) if insert_pos < 0 else insert_pos
        target[position:position] = affected
        if enabled:
            self._enabled_mod_order = tuple(target)
            if not affected_ids <= self._enabled_mod_ids:
                self._disabled_mod_order = tuple(mod_id for mod_id in self._disabled_mod_order
                                                 if mod_id not in affected_ids)
                self._enabled_mod_ids.update(affected_ids)
        else:
            self._disabled_mod_order = tuple(target)
            if not self._enabled_mod_ids.isdisjoint(affected_ids):
                self._enabled_mod_order = tuple(mod_id for mod_id in self._enabled_mod_order
                                                if mod_id not in affected_ids)
                self._enabled_mod_ids.difference_update(affected_ids)
        self._update_mod_membership((self._mod_map[mod_id] for mod_id in affected), self._enabled_mod_ids)
        return ModOperationResult(True, affected_mods=affected)

    def enable_all_mods(self) -> ModOperationResult:
        return self.enable_mods(self._disabled_mod_order)

    def disable_all_mods(self) -> ModOperationResult:
        affected = self.enabled_mod_order
        self._apply_enabled_order([])
        return ModOperationResult(True, affected_mods=affected)

    def _apply_enabled_order(self, order: List[str]):
        enabled_ids = set(order)
        if enabled_ids != self._enabled_mod_ids:
            mods = self._mod_map.values()
            self._disabled_mod_order = self._sort_disabled_mods(mods, enabled_ids)
            self._update_mod_membership(mods, enabled_ids)
            self._enabled_mod_ids = enabled_ids
        self._enabled_mod_order = tuple(order)

    @staticmethod
    def _update_mod_membership(
        mods: Iterable[Mod], enabled_ids: set[str], *, reset_disabled_issues: bool = False,
    ):
        for mod in mods:
            was_enabled = mod.is_enabled
            mod.is_enabled = mod.id in enabled_ids
            if not mod.is_enabled and (was_enabled or reset_disabled_issues):
                mod.clear_issues()

    @staticmethod
    def _sort_disabled_mods(mods: Iterable[Mod], enabled_ids: set[str]) -> tuple[str, ...]:
        disabled = (mod for mod in mods if mod.id not in enabled_ids)
        return tuple(mod.id for mod in sorted(disabled, key=lambda mod: mod.display_name.lower()))

    def reorder_enabled_mods(self, new_order: List[str]):
        if len(new_order) != len(self._enabled_mod_ids) or set(new_order) != self._enabled_mod_ids:
            logger.warning("Rejected incomplete or duplicate enabled Mod order")
            return False
        self._enabled_mod_order = tuple(new_order)
        return True

    def apply_dependency_repair(self, order: list[str]) -> ModOperationResult:
        final_ids = set(order)
        if (len(final_ids) != len(order) or not self._enabled_mod_ids <= final_ids
                or not final_ids <= self._mod_map.keys()):
            return ModOperationResult(False, "Invalid repaired Mod order")
        added = [mod_id for mod_id in order if mod_id not in self._enabled_mod_ids]
        if added:
            self.enable_mods(added)
        self._enabled_mod_order = tuple(order)
        return ModOperationResult(True, affected_mods=added)

    def add_tag_to_mod(self, mod_id: str, tag: str) -> bool:
        mod = self.get_mod_by_id(mod_id)
        if not mod:
            return False
        if tag in mod.tags:
            return False
        mod.add_tag(tag)
        self.update_mod_metadata(mod)
        return True

    def remove_tag_from_mod(self, mod_id: str, tag: str) -> bool:
        mod = self.get_mod_by_id(mod_id)
        if not mod:
            return False
        if tag not in mod.tags:
            return False
        mod.remove_tag(tag)
        self.update_mod_metadata(mod)
        return True

    def set_mod_color(self, mod_id: str, color: Optional[str]) -> bool:
        mod = self.get_mod_by_id(mod_id)
        if not mod:
            return False
        mod.custom_color = color
        self.update_mod_metadata(mod)
        return True

    def set_mod_note(self, mod_id: str, note: Optional[str]) -> bool:
        mod = self.get_mod_by_id(mod_id)
        if not mod:
            return False
        mod.note = note.strip() if note and note.strip() else None
        self.update_mod_metadata(mod)
        return True

    def batch_set_ignored_issues(self, operations: List[Tuple[str, "ModIssueStatus", bool]]) -> List[str]:
        previous = {}
        for mod_id, issue, ignored in operations:
            mod = self.get_mod_by_id(mod_id)
            if not mod:
                continue
            metadata = mod.custom_meta
            if mod_id not in previous:
                previous[mod_id] = (mod, metadata.ignored_issues_set.copy())
            if ignored:
                metadata.ignore_issue(issue)
            else:
                metadata.unignore_issue(issue)

        affected = []
        for mod, ignored in previous.values():
            if mod.custom_meta.ignored_issues_set != ignored:
                self.update_mod_metadata(mod)
                affected.append(mod.id)
        return affected

    def prepare_mod_deletion(self, requested: dict[str, Mod | None]) -> Callable[[], ModOperationResult]:
        mods = {
            mod_id: Mod(id=mod_id, path=mod.path, mod_type=mod.mod_type, source=mod.source)
            if mod is not None else None
            for mod_id, mod in requested.items()
        }
        paths = self._catalog_paths()
        delete = self._config_manager.create_mod_deleter()
        return lambda: self._delete_mod_files(mods, paths, delete)

    def _catalog_paths(self) -> tuple[tuple[str, str], ...]:
        return tuple((mod.id, mod.path) for mod in self._mod_map.values())

    @staticmethod
    def _delete_mod_files(requested, paths, delete) -> ModOperationResult:
        errors = []
        affected = []
        shared_paths = ModManager._mods_with_overlapping_paths(paths) if any(requested.values()) else set()
        for mod_id, mod in requested.items():
            if mod is None:
                errors.append(f"Mod not found: {mod_id}")
            elif mod_id in shared_paths:
                logger.warning("Refusing to delete a Mod with a shared or overlapping path: %s", mod_id)
                errors.append(f"Mod shares its files with another Mod: {mod_id}")
            elif delete(mod):
                affected.append(mod_id)
            else:
                errors.append(f"Failed to delete Mod: {mod_id}")

        return ModOperationResult(not errors, affected_mods=affected, errors=errors)

    def apply_mod_deletion(self, result: ModOperationResult, requested: dict[str, Mod | None]) -> ModOperationResult:
        deleted = {mod_id for mod_id in result.affected_mods
                   if self._mod_map.get(mod_id) is requested[mod_id]}
        if deleted:
            entries = self._metadata_entries()
            for mod_id in deleted:
                del self._mod_map[mod_id]
                if entries.pop(mod_id, None) is not None:
                    self._metadata_dirty = True
            self._enabled_mod_ids.difference_update(deleted)
            self._enabled_mod_order = tuple(mod_id for mod_id in self._enabled_mod_order if mod_id not in deleted)
            self._disabled_mod_order = tuple(mod_id for mod_id in self._disabled_mod_order if mod_id not in deleted)
            self._id_comparer, self._resolver = self._build_catalog_index(
                self.all_mods, self._id_comparer.case_sensitive,
            )

        return result

    @staticmethod
    def _mods_with_overlapping_paths(catalog_paths) -> set[str]:
        paths_by_parent: dict[str, dict[str, list[str]]] = defaultdict(dict)
        for mod_id, raw_path in catalog_paths:
            if not raw_path:
                continue
            try:
                path = Path(raw_path)
                paths_by_parent[str(path.parent)].setdefault(path.name, []).append(mod_id)
            except (OSError, RuntimeError, TypeError, ValueError):
                logger.warning("Could not resolve the location of Mod %s", mod_id)

        owners: dict[Path, list[str]] = defaultdict(list)
        for directory, entries in paths_by_parent.items():
            parent = Path(directory)
            ordinary = ModManager._scan_ordinary_entries(parent, entries) if len(entries) >= 16 else {}
            for name, mod_ids in entries.items():
                try:
                    resolved = ordinary.get(name)
                    if resolved is None:
                        resolved = (parent / name).resolve()
                    owners[resolved].extend(mod_ids)
                except (OSError, RuntimeError, TypeError, ValueError):
                    logger.warning("Could not resolve the location of Mods %s", mod_ids)

        shared_paths = set()
        for path, mod_ids in owners.items():
            if len(mod_ids) > 1:
                shared_paths.add(path)
            for parent in path.parents:
                if parent in owners:
                    shared_paths.update((path, parent))
        return {mod_id for path in shared_paths for mod_id in owners[path]}

    @staticmethod
    def _scan_ordinary_entries(parent: Path, entries: dict[str, list[str]]) -> dict[str, Path]:
        # Resolve the parent once. Exact names and ordinary entries can reuse it.
        # Aliases, reparse points and unreadable entries still go through resolve().
        ordinary = {}
        try:
            resolved_parent = parent.resolve(strict=True)
            with os.scandir(resolved_parent) as directory:
                for entry in directory:
                    if entry.name not in entries:
                        continue
                    try:
                        metadata = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    reparse = getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    if not (reparse or stat.S_ISLNK(metadata.st_mode)):
                        ordinary[entry.name] = resolved_parent / entry.name
                        if len(ordinary) == len(entries):
                            break
        except (OSError, RuntimeError, ValueError):
            pass
        return ordinary

    def load_profile(self, profile: ModProfile) -> ModOperationResult:
        if not profile:
            return ModOperationResult(False, message="Profile is None")

        profile_mod_ids = self._known_mod_order(profile.mod_order)
        self._apply_enabled_order(profile_mod_ids)
        return ModOperationResult(True, affected_mods=profile_mod_ids.copy())

    def _known_mod_order(self, order: Iterable[str]) -> list[str]:
        return list(dict.fromkeys(mod_id for mod_id in order if mod_id in self._mod_map))

    def snapshot_profile(self, profile: ModProfile, *, enabled_order: Sequence[str] | None = None) -> ModProfile:
        enabled_order = self._enabled_mod_order if enabled_order is None else enabled_order
        enabled_ids = set(enabled_order)
        # Keep missing references in order, after the same number of surviving enabled entries.
        missing_at: dict[int, list[str]] = defaultdict(list)
        position = 0
        for mod_id in profile.mod_order:
            if mod_id in enabled_ids:
                position += 1
            elif mod_id not in self._mod_map and mod_id in profile.mod_references:
                missing_at[position].append(mod_id)

        order = []
        for position, mod_id in enumerate(enabled_order):
            order.extend(missing_at[position])
            order.append(mod_id)
        order.extend(missing_at[len(enabled_order)])

        references = {mod_id: self._mod_map[mod_id].to_reference() if mod_id in self._mod_map
                      else profile.mod_references[mod_id].copy() for mod_id in order}
        return replace(profile, mod_order=order, mod_references=references, game_version=self._game_version)

    def save_to_profile(self, name: str, profile: ModProfile) -> Optional[ModProfile]:
        return self._config_manager.save_profile(name, self.snapshot_profile(profile))

    def create_profile(self, name: str, description: str = "", *, game_options=None) -> Optional[ModProfile]:
        return self._config_manager.create_profile(
            name, description, self._enabled_mod_order, self._game_version, self.get_mod_by_id,
            game_options=game_options,
        )

    def export_profile(self, profile_name: str, export_path: str) -> bool:
        return self._config_manager.export_profile(profile_name, export_path, self.get_mod_by_id)

    def export_metadata(self, export_path: str) -> bool:
        return self._config_manager.export_mod_metadata(export_path, self._mod_map.values())

    def import_metadata(self, import_path: str) -> set[str] | None:
        metadata = self._config_manager.import_mod_metadata(import_path)
        if metadata is None:
            return None

        matched = set()
        updates = {}
        entries = self._metadata_entries().copy()
        for mod_id, data in metadata.items():
            mod = self.get_mod_by_id(mod_id)
            if mod is None:
                continue
            matched.add(mod_id)
            custom = deepcopy(mod.custom_meta)
            custom.update_from_data(data)
            if custom == mod.custom_meta:
                continue
            update = ModCustomMetaSerializer.serialize(custom)
            updates[mod_id] = update
            self._store_metadata_entry(entries, mod_id, update)

        if not matched or not (updates or self._metadata_dirty):
            return matched
        if not self._config_manager.save_mod_metadata(entries):
            return None
        self._metadata = entries
        self._metadata_dirty = False
        for mod_id, data in updates.items():
            self._mod_map[mod_id].update_custom_metadata(data)
        if updates:
            self.mark_content_changed()
        return matched

    def get_enabled_mods(self) -> List[Mod]:
        return [self._mod_map[mod_id] for mod_id in self._enabled_mod_order]

    def get_disabled_mods(self) -> List[Mod]:
        return [self._mod_map[mod_id] for mod_id in self._disabled_mod_order]

    def is_mod_enabled(self, mod_id: str) -> bool:
        return mod_id in self._enabled_mod_ids

    def get_mod_dependencies(self, mod_id: str) -> Set[str]:
        return set(self._resolver.get_required_dependencies(mod_id)) if self._resolver else set()

    def clear_all(self):
        self._mod_map.clear()
        self._enabled_mod_ids.clear()
        self._enabled_mod_order = self._disabled_mod_order = ()
        self._metadata = None
        self._metadata_dirty = False
        self._game_version = ""
        self._id_comparer = None
        self._resolver = None
