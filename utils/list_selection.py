from collections.abc import Sequence
from typing import Set, Optional

from yh_mods_manager_sdk import ListType, ListItemState


class ListSelectionManager:
    """统一的列表选择管理器 - 管理两个列表的选择状态"""

    def __init__(self):
        self._selected_mod_ids: Set[str] = set()
        self._primary_selection: Optional[str] = None
        self._active_list: Optional[ListType] = None

    def clear_selection(self):
        """清除所有选择"""
        self._selected_mod_ids.clear()
        self._primary_selection = None
        self._active_list = None

    def set_selection(self, mod_ids: Sequence[str], list_type: ListType):
        self._selected_mod_ids = set(mod_ids)
        self._primary_selection = mod_ids[-1] if mod_ids else None
        self._active_list = list_type if mod_ids else None

    def get_state(self, mod_id: str) -> ListItemState:
        """获取指定mod的状态"""
        if mod_id not in self._selected_mod_ids:
            return ListItemState.NONE
        state = ListItemState.MULTI_SELECTED if self.is_multi_select() else ListItemState.GLOBAL_SELECTED
        return state | ListItemState.SELECTED

    def is_selected(self, mod_id: str) -> bool:
        """是否被选中"""
        return mod_id in self._selected_mod_ids

    def is_multi_select(self) -> bool:
        """是否处于多选状态"""
        return len(self._selected_mod_ids) > 1

    def get_selected_ids(self) -> Set[str]:
        """获取所有选中的mod id"""
        return self._selected_mod_ids.copy()

    def get_primary_selection(self) -> Optional[str]:
        """获取主选中项"""
        return self._primary_selection

    def get_active_list(self) -> Optional[ListType]:
        """获取当前活动列表"""
        return self._active_list

    def can_select_in_list(self, list_type: ListType) -> bool:
        """检查是否可以在指定列表中选择"""
        return self._active_list is None or self._active_list == list_type
