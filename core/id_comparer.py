"""
ID比较工具模块
统一管理Mod ID的比较逻辑，支持大小写敏感/不敏感配置
"""

from collections.abc import Iterable, Iterator
from typing import Dict, List, Optional, Set

from yh_mods_manager_sdk import Mod, ModSource


class IdComparer:
    """ID比较工具类
    
    统一管理：
    - original_id_map: 原始ID到软件内部ID的映射
    - 大小写敏感/不敏感的比较逻辑
    
    """

    def __init__(self, case_sensitive: bool = False):
        self.case_sensitive = case_sensitive
        self._original_id_map: Dict[str, List[str]] = {}
        self._mod_sources: Dict[str, ModSource] = {}

    def build_from_mods(self, mods: Iterable[Mod]):
        """从Mod列表构建映射"""
        self._original_id_map.clear()
        self._mod_sources.clear()

        for mod in {mod.id: mod for mod in mods}.values():
            self._mod_sources[mod.id] = mod.source
            for key in dict.fromkeys(self.normalize_id(ref) for ref in mod.reference_ids):
                self._original_id_map.setdefault(key, []).append(mod.id)

    def normalize_id(self, id_str: str) -> str:
        return id_str if self.case_sensitive else id_str.lower()

    def ids_equal(self, id1: str, id2: str) -> bool:
        return self.normalize_id(id1) == self.normalize_id(id2)

    def find_matching_id(self, target_id: str, id_list: List[str]) -> Optional[str]:
        target_key = self.normalize_id(target_id)
        return next((mod_id for mod_id in id_list if self.normalize_id(mod_id) == target_key), None)

    def iter_reference_matches(self, reference: str) -> Iterator[str]:
        return iter(self._original_id_map.get(self.normalize_id(reference), ()))

    def resolve_original_id(self, original_id: str, enabled_set: Optional[Set[str]] = None,
                            prefer_steam: bool = False) -> Optional[str]:
        """将原始ID解析为软件内部ID
        
        优先级：
        1. 如果提供了enabled_set，优先返回已启用的mod
        2. 默认本地优先（LOCAL > WORKSHOP）
        3. 如果prefer_steam=True，则Steam优先（WORKSHOP > LOCAL）
        4. 完全不匹配则返回None
        
        Args:
            original_id: Mod的原始ID
            enabled_set: 已启用的mod ID集合（可选）
            prefer_steam: 是否优先使用Steam版本（默认False，本地优先）
        
        Returns:
            匹配的软件内部ID，未找到返回None
        """
        candidates = self._original_id_map.get(self.normalize_id(original_id))
        if not candidates:
            return None

        if enabled_set:
            enabled = next((mod_id for mod_id in candidates if mod_id in enabled_set), None)
            if enabled is not None:
                return enabled

        def get_priority(inner_mod_id: str) -> int:
            source = self._mod_sources[inner_mod_id]
            if source.type == "local":
                return 0 if not prefer_steam else 2
            elif source.type == "workshop":
                return 0 if prefer_steam and source.provider == "steam" else 2
            elif source.type == "builtin":
                return 1
            return 3

        return min(candidates, key=get_priority)

    def get_all_mod_ids_by_original_id(self, original_id: str, enabled_set: Optional[Set[str]] = None) -> List[str]:
        """根据原始ID获取所有匹配的mod ID
        
        Args:
            original_id: Mod的原始ID
            enabled_set: 已启用的mod ID集合（可选，用于过滤）
        
        Returns:
            匹配的mod ID列表
        """
        candidates = self._original_id_map.get(self.normalize_id(original_id))
        if not candidates:
            return []
        if enabled_set is None:
            return candidates.copy()

        return [mod_id for mod_id in candidates if mod_id in enabled_set]

    def has_original_id(self, original_id: str) -> bool:
        """检查原始ID是否存在
        
        Args:
            original_id: Mod的原始ID
        
        Returns:
            是否存在
        """
        return self.normalize_id(original_id) in self._original_id_map
