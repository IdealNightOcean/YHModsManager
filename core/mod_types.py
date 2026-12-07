"""
Mod模块类型定义
统一管理Mod相关的数据类型，避免重复定义
遵循DRY原则
"""

from dataclasses import dataclass, field
from typing import List, Literal


@dataclass
class ModOperationResult:
    """Mod操作结果
    
    用于表示Mod启用/禁用/删除等操作的结果
    """
    success: bool
    message: str = ""
    affected_mods: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    change: 'ModStateChange | None' = None


@dataclass(frozen=True)
class ModStateChange:
    revision: int
    enabled: tuple[str, ...]
    disabled: tuple[str, ...]
    added: tuple[str, ...]
    removed: tuple[str, ...]
    enabled_order: tuple[str, ...]
    disabled_order: tuple[str, ...]
    enabled_order_changed: bool
    disabled_order_changed: bool
    catalog_refreshed: bool

    @property
    def order_changed(self) -> bool:
        return self.enabled_order_changed or self.disabled_order_changed


@dataclass(frozen=True)
class LoadOrderViolation:
    mod_id: str
    mod_name: str
    target_original_id: str
    relation: Literal["before", "after"]
