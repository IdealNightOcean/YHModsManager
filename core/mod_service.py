"""
Mod服务层
统一管理Mod相关的业务逻辑，作为UI层和数据层之间的桥梁
遵循单一职责原则，将业务逻辑从UI层和MainWindow中抽离
"""

from itertools import chain
from typing import Callable, List, Optional, TypeVar

from yh_mods_manager_sdk import Mod, ModProfile
from yh_mods_manager_sdk.enum_types import ListType, ModIssueStatus
from .dependency_resolver import DependencyResolver
from .event_bus import Event, EventBus, EventType
from .mod_manager import ModManager
from .mod_types import LoadOrderViolation, ModOperationResult, ModStateChange


T = TypeVar("T")


class ModService:
    """Mod服务层 - 统一的业务逻辑入口
    
    职责：
    1. Mod启用/禁用操作
    2. 加载顺序管理
    3. 依赖关系验证
    4. 拓扑排序
    
    不负责：
    - UI更新（由调用方处理）
    - 数据持久化（由ModManager处理）
    """

    def __init__(self, mod_manager: ModManager, event_bus: EventBus | None = None):
        self._manager = mod_manager
        self._event_bus = event_bus if event_bus is not None else EventBus()
        self._revision = 0

    @property
    def event_bus(self) -> EventBus:
        return self._event_bus

    @property
    def manager(self) -> ModManager:
        return self._manager

    @property
    def resolver(self) -> Optional[DependencyResolver]:
        return self._manager.resolver

    @property
    def revision(self) -> int:
        return self._revision

    def _commit(
        self, operation: Callable[..., T], *args,
        catalog_refreshed: bool = False, source: str | None = None,
    ) -> T:
        before_enabled, before_disabled = self._manager.order_snapshot()
        before_resolver = self.resolver
        result = operation(*args)
        enabled_order, disabled_order = self._manager.order_snapshot()
        enabled_order_changed = enabled_order != before_enabled
        disabled_order_changed = disabled_order != before_disabled
        if not (enabled_order_changed or disabled_order_changed or catalog_refreshed):
            return result

        resolver = self.resolver
        catalog_changed = resolver is not before_resolver
        added = removed = enabled = disabled = ()
        if catalog_changed:
            before_ids = before_resolver.mods if before_resolver else {}
            current_ids = resolver.mods if resolver else {}
            added = tuple(mod_id for mod_id in chain(enabled_order, disabled_order) if mod_id not in before_ids)
            removed = tuple(mod_id for mod_id in chain(before_enabled, before_disabled) if mod_id not in current_ids)
        # A transfer within the same catalog changes membership on both sides.
        if catalog_changed or (enabled_order_changed and disabled_order_changed):
            previously_enabled = set(before_enabled)
            now_enabled = set(enabled_order)
            removed_ids = set(removed)
            enabled = tuple(mod_id for mod_id in enabled_order if mod_id not in previously_enabled)
            disabled = tuple(mod_id for mod_id in before_enabled if mod_id not in now_enabled and mod_id not in removed_ids)
        if resolver and (catalog_refreshed or enabled or disabled or removed):
            enabled_ids = self._manager.enabled_mod_ids
            to_validate = set(enabled_order if catalog_refreshed else enabled)
            if not catalog_refreshed:
                to_validate.update(resolver.get_required_dependents(chain(enabled, disabled)))
                if removed and before_resolver:
                    to_validate.update(before_resolver.get_required_dependents(removed))
            for mod_id, missing in resolver.iter_missing_dependencies(to_validate.intersection(enabled_ids), enabled_ids):
                self._set_issue(self._manager.get_mod_by_id(mod_id), ModIssueStatus.MISSING_DEPENDENCIES, missing)
        self._revision += 1
        change = ModStateChange(
            self._revision, enabled, disabled, added, removed, enabled_order, disabled_order,
            enabled_order_changed, disabled_order_changed, catalog_refreshed,
        )
        if isinstance(result, ModOperationResult):
            result.change = change
        self._event_bus.emit(Event(EventType.MODS_CHANGED, {"change": change}, source=source))
        return result

    def replace_scanned_mods(
        self, mods: List[Mod], case_sensitive: bool, game_version: str, profile: ModProfile | None = None,
        *, publish_metadata: Callable[[], None] | None = None,
    ) -> ModStateChange | None:
        def install_scan():
            enabled_order = profile.mod_order if profile is not None else None
            self._manager.set_mods(mods, case_sensitive, enabled_order=enabled_order)
            self._manager.set_game_version(game_version)
            if publish_metadata is not None:
                publish_metadata()
            return ModOperationResult(True)

        return self._commit(install_scan, catalog_refreshed=True).change

    def enable_mods(self, mod_ids: List[str], insert_pos: int = -1, *, source: str | None = None) -> ModOperationResult:
        return self._commit(self._manager.enable_mods, mod_ids, insert_pos, source=source)

    def disable_mods(self, mod_ids: List[str], insert_pos: int = -1, *, source: str | None = None) -> ModOperationResult:
        return self._commit(self._manager.disable_mods, mod_ids, insert_pos, source=source)

    def move_mods(self, mod_ids: List[str], target: ListType, before_id: str | None) -> ModOperationResult:
        enabled, disabled = self._manager.order_snapshot()
        order = enabled if target == ListType.ENABLED else disabled
        if before_id is not None and before_id not in order:
            return ModOperationResult(False, "Drop target no longer exists")
        moving = set(mod_ids)
        index = len(order) if before_id is None else order.index(before_id)
        position = sum(mod_id not in moving for mod_id in order[:index])
        command = self.enable_mods if target == ListType.ENABLED else self.disable_mods
        return command(mod_ids, position)

    def move_selected_mods(self, mod_ids: List[str], visible_ids: set[str], step: int) -> bool:
        order, _ = self._manager.order_snapshot()
        visible = [mod_id for mod_id in order if mod_id in visible_ids]
        selected = set(mod_ids)
        indexes = [index for index, mod_id in enumerate(visible) if mod_id in selected]
        if not indexes or indexes[0] + step < 0 or indexes[-1] + step >= len(visible):
            return False
        for index in indexes if step < 0 else reversed(indexes):
            adjacent = index + step
            visible[index], visible[adjacent] = visible[adjacent], visible[index]
        reordered = iter(visible)
        return self.reorder_enabled_mods([
            next(reordered) if mod_id in visible_ids else mod_id for mod_id in order
        ])

    def reorder_enabled_mods(self, new_order: List[str], *, source: str | None = None):
        return self._commit(self._manager.reorder_enabled_mods, new_order, source=source)

    def apply_dependency_repair(self, order: list[str]) -> ModOperationResult:
        return self._commit(self._manager.apply_dependency_repair, order)

    def enable_all_mods(self) -> ModOperationResult:
        return self._commit(self._manager.enable_all_mods)

    def disable_all_mods(self) -> ModOperationResult:
        return self._commit(self._manager.disable_all_mods)

    def refresh_diagnostics(self, describe_order_error: Callable[[LoadOrderViolation], str]) -> bool:
        resolver = self.resolver
        if resolver is None:
            return False
        enabled_order, _ = self._manager.order_snapshot()
        errors, missing_issues = resolver.validate(enabled_order)
        order_details: dict[str, dict[str, None]] = {}
        for error in errors:
            order_details.setdefault(error.mod_id, {})[describe_order_error(error)] = None

        changed = False
        for mod_id in enabled_order:
            mod = resolver.mods[mod_id]
            changed |= self._set_issue(mod, ModIssueStatus.MISSING_DEPENDENCIES, missing_issues.get(mod_id))
            messages = order_details.get(mod_id)
            changed |= self._set_issue(mod, ModIssueStatus.ORDER_ERROR, list(messages) if messages else None)
        if changed:
            self._manager.mark_content_changed()
        return changed

    def is_mod_enabled(self, mod_id: str) -> bool:
        return self._manager.is_mod_enabled(mod_id)

    def get_mod_by_id(self, mod_id: str) -> Optional[Mod]:
        return self._manager.get_mod_by_id(mod_id)

    @staticmethod
    def _set_issue(mod: Mod, status: ModIssueStatus, details: list[str] | None) -> bool:
        changed = mod.has_issue(status) != bool(details)
        if changed:
            if details:
                mod.add_issue(status)
            else:
                mod.remove_issue(status)
        if details or mod.mod_issues_details:
            messages = details or []
            if mod.get_issue_details(status) != messages:
                mod.set_issue_details(status, messages)
                changed = True
        return changed

    def delete_mods(
        self, mod_ids: List[str], *,
        run_io: Callable[[Callable[[], ModOperationResult]], ModOperationResult],
    ) -> ModOperationResult:
        requested = {mod_id: self._manager.get_mod_by_id(mod_id) for mod_id in mod_ids}
        result = run_io(self._manager.prepare_mod_deletion(requested))
        return self._commit(self._manager.apply_mod_deletion, result, requested)

    def load_profile(self, profile: ModProfile, *, select_profile: Callable[[], None] | None = None) -> ModOperationResult:
        """Update the active profile before publishing its Mod order."""
        def apply_profile():
            result = self._manager.load_profile(profile)
            if result.success and select_profile is not None:
                select_profile()
            return result

        return self._commit(apply_profile)

    @property
    def all_mods(self) -> List[Mod]:
        return self._manager.all_mods

    @property
    def enabled_mod_order(self) -> List[str]:
        return self._manager.enabled_mod_order

    @property
    def disabled_mod_order(self) -> List[str]:
        return self._manager.disabled_mod_order

    def get_enabled_mods(self) -> List[Mod]:
        return self._manager.get_enabled_mods()

    def get_disabled_mods(self) -> List[Mod]:
        return self._manager.get_disabled_mods()
