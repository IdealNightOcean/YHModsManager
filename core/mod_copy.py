"""Detach Mods before handing them to plugin callbacks or background jobs."""

from collections.abc import Callable, Generator
from copy import deepcopy
from time import perf_counter
from typing import Any, TypeVar

from yh_mods_manager_sdk import Mod, ModCustomMeta, ModIdentity, ModIssueStatus, ModMetadata, ModSource, ModType


_ATOMIC_TYPES = {str, int, bool, type(None), ModIssueStatus, ModType}
_RECORD_TYPES = {Mod, ModCustomMeta, ModIdentity, ModMetadata, ModSource}
_Record = TypeVar("_Record")


def _copy_field(value: Any, memo: dict[int, Any]) -> Any:
    cls = type(value)
    if cls in _ATOMIC_TYPES:
        return value
    key = id(value)
    if key in memo:
        return memo[key]
    # Use the SDK records' plain instance state, with deepcopy for plugin extensions.
    if cls in _RECORD_TYPES and "__deepcopy__" not in vars(value):
        result = object.__new__(cls)
        memo[key] = result
        for name, field in vars(value).items():
            result.__dict__[name] = _copy_field(field, memo)
        return result
    if cls in (list, set) and all(type(item) in _ATOMIC_TYPES for item in value):
        result = value.copy()
        memo[key] = result
        return result
    if cls is dict:
        result = {}
        memo[key] = result
        for name, field in value.items():
            result[_copy_field(name, memo)] = _copy_field(field, memo)
        return result
    if cls is list:
        result = []
        memo[key] = result
        result.extend(_copy_field(item, memo) for item in value)
        return result
    return deepcopy(value, memo)


def copy_mod(mod: Mod | None) -> Mod | None:
    return _copy_field(mod, {})


def copy_mods(mods: list[Mod]) -> list[Mod]:
    result: list[Mod] = []
    memo: dict[int, Any] = {id(mods): result}
    result.extend(_copy_field(mod, memo) for mod in mods)
    return result


def copy_mapping_batches(
    records: dict[str, _Record], check_current: Callable[[], None],
) -> Generator[None, None, dict[str, _Record]]:
    result: dict[str, _Record] = {}
    if records:
        memo: dict[int, Any] = {id(records): result}
        deadline = perf_counter() + 0.010
        for key, value in records.copy().items():
            result[key] = _copy_field(value, memo)
            if perf_counter() >= deadline:
                yield
                check_current()
                deadline = perf_counter() + 0.010
    check_current()
    return result
