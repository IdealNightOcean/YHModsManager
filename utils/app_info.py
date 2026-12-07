"""应用资源配置：统一默认值，进程内只读取一次。"""

import json
import logging
import sys
from functools import lru_cache
from pathlib import PureWindowsPath
from types import MappingProxyType
from typing import Any, Mapping

from .file_utils import get_resource_path

logger = logging.getLogger(__name__)

_DEFAULTS = {
    "tool_name": "Mods Manager",
    "current_version": "1.0.0",
    "version_check_url": "https://idealnightocean.github.io/YHModsManager/version.json",
    "dev_version_check_url": "http://127.0.0.1:8765/version.json",
    "update_channel": "stable",
    "update_check_cache_seconds": 600,
    "github_repo": "IdealNightOcean/YHModsManager",
    "license": "AGPL v3",
    "author": "NightOcean",
    "app_paths": {
        "logs_crash": ["logs", "crash"],
        "user_config": ["config"],
        "plugins": ["plugins"],
        "plugin_cache": ["cache", "plugins_code"],
    },
    "plugin_dirs": {"game": "game", "feature": "feature"},
}


def _merge_defaults(defaults: dict, data: dict) -> dict:
    result = dict(data)
    for key, default in defaults.items():
        value = data.get(key, default)
        if type(value) is not type(default):
            value = default
        if isinstance(default, dict):
            value = _merge_defaults(default, value)
        elif isinstance(default, list) and (not value or any(not isinstance(part, str) for part in value)):
            value = default
        result[key] = value
    return result


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def _safe_path_part(value: object) -> bool:
    return (
        isinstance(value, str) and bool(value) and value not in (".", "..")
        and not value.endswith((".", " "))
        and not any(char in '/\\<>:"|?*' or ord(char) < 32 for char in value)
        and not PureWindowsPath(value).is_reserved()
    )


@lru_cache(maxsize=1)
def get_app_info() -> Mapping[str, Any]:
    try:
        with open(get_resource_path("config/app_info.json"), encoding="utf-8") as source:
            data = json.load(source)
        if not isinstance(data, dict):
            raise ValueError("App info must be a JSON object")
    except (OSError, ValueError) as error:
        logger.debug("Using default app info: %s", error)
        data = {}
    if not getattr(sys, "frozen", False):
        data["update_channel"] = "dev"
    merged = _merge_defaults(_DEFAULTS, data)
    for key, fallback in _DEFAULTS["app_paths"].items():
        if not all(_safe_path_part(part) for part in merged["app_paths"][key]):
            logger.warning("Ignoring invalid application directory setting %s", key)
            merged["app_paths"][key] = fallback
    merged["plugin_dirs"] = {
        key: merged["plugin_dirs"][key] if _safe_path_part(merged["plugin_dirs"][key]) else fallback
        for key, fallback in _DEFAULTS["plugin_dirs"].items()
    }
    return _freeze(merged)
