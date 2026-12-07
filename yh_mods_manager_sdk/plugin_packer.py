"""
插件打包工具
将插件源代码打包成 .vpkg 文件
支持双插件体系：游戏插件和功能插件分别输出到不同目录
"""

import fnmatch
import json
import logging
import os
import re
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Optional, List

from .menu import PluginType

logger = logging.getLogger(__name__)

PLUGIN_EXTENSION = ".vpkg"
PLUGIN_MANIFEST = "manifest.json"
SDK_MAJOR = 2


def manifest_sdk_compatible(data: dict) -> bool:
    sdk_major = data.get("sdk_major")
    return type(sdk_major) is int and sdk_major == SDK_MAJOR


def _validate_manifest(data: dict, expected_type: Optional[PluginType] = None, *, require_sdk: bool = True) -> dict:
    if not isinstance(data, dict):
        raise ValueError("Plugin manifest must be a JSON object")
    plugin_type = PluginType(data.get("plugin_type", expected_type or PluginType.GAME))
    if expected_type is not None and plugin_type != expected_type:
        raise ValueError(f"Expected a {expected_type.value} plugin, got {plugin_type.value}")
    if require_sdk and not manifest_sdk_compatible(data):
        raise ValueError(f"Unsupported plugin API; use a manifest for SDK {SDK_MAJOR}")
    plugin_id = data.get("plugin_id")
    if not isinstance(plugin_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", plugin_id):
        raise ValueError("Invalid or missing plugin_id in manifest")
    default_entry = "adapter" if plugin_type == PluginType.GAME else "plugin"
    entry = data.get("entry_point", default_entry)
    if not isinstance(entry, str) or not entry.isidentifier():
        raise ValueError("Plugin entry_point must be a module name")
    manifest = {**data, "plugin_type": plugin_type.value, "entry_point": entry}
    for field in ("supported_app_versions", "supported_game_versions"):
        if field in manifest:
            versions = manifest[field]
            if not isinstance(versions, list) or any(not isinstance(v, str) or not v.strip() for v in versions):
                raise ValueError(f"{field} must be a list of version strings")
            manifest[field] = [version.strip() for version in versions]
    return manifest


def read_plugin_manifest(archive: zipfile.ZipFile, expected_type: Optional[PluginType] = None, *,
                         require_sdk: bool = True) -> dict:
    files = set()
    for member in archive.infolist():
        name = member.filename.rstrip("/")
        if "\\" in name or any(part in {"", ".", ".."} or ":" in part for part in name.split("/")):
            raise ValueError(f"Invalid plugin archive path: {member.filename}")
        key = name.casefold()
        if key in files:
            raise ValueError(f"Duplicate plugin archive path: {member.filename}")
        files.add(key)
    try:
        data = json.loads(archive.read(PLUGIN_MANIFEST).decode("utf-8"))
    except KeyError as error:
        raise ValueError(f"Missing {PLUGIN_MANIFEST}") from error
    if not isinstance(data, dict) or not {"plugin_type", "entry_point"}.issubset(data):
        raise ValueError("Packaged plugin manifest requires plugin_type and entry_point")
    manifest = _validate_manifest(data, expected_type, require_sdk=require_sdk)
    entry_file = f"{manifest['entry_point']}.py"
    if entry_file not in archive.namelist():
        raise ValueError(f"Missing entry point: {entry_file}")
    return manifest


class PluginPacker:
    """插件打包器"""

    @staticmethod
    def pack(plugin_dir: str, output_dir: str = None,
             exclude_files: List[str] = None,
             plugin_type: Optional[PluginType] = None) -> Optional[str]:
        """打包插件
        
        Args:
            plugin_dir: 插件源代码目录
            output_dir: 输出目录，默认为 plugins 目录
            exclude_files: 排除的文件列表
            plugin_type: 插件类型
            
        Returns:
            打包后的文件路径，失败返回 None
        """
        plugin_path = Path(plugin_dir)
        if not plugin_path.exists():
            raise FileNotFoundError(f"Plugin directory not found: {plugin_dir}")

        config_file = plugin_path / PLUGIN_MANIFEST
        if not config_file.exists():
            raise FileNotFoundError(f"Plugin config not found: {config_file}")

        with open(config_file, 'r', encoding='utf-8') as f:
            config_data = json.load(f)

        config_data = _validate_manifest(config_data, plugin_type)
        plugin_type = PluginType(config_data["plugin_type"])
        plugin_id = config_data["plugin_id"]
        source_dir = config_data.get("source_dir", ".")
        if not isinstance(source_dir, str) or Path(source_dir).is_absolute():
            raise ValueError("source_dir must be a relative directory")
        source_path = (plugin_path / source_dir).resolve()
        if not source_path.is_relative_to(plugin_path.resolve().parent):
            raise ValueError("source_dir must stay within the plugin directory or its siblings")
        if not source_path.is_dir():
            raise ValueError(f"Plugin source directory not found: {source_path}")

        if output_dir is None:
            output_dir = plugin_path.parent.parent / "plugins" / plugin_type.value
        else:
            output_dir = Path(output_dir) / plugin_type.value

        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        output_file = output_path / f"{plugin_id}{PLUGIN_EXTENSION}"

        exclude_files = exclude_files or ["__pycache__", "*.pyc", ".git", ".idea", "*.md"]

        manifest = PluginPacker._build_manifest(config_data, plugin_type)

        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(dir=output_path, suffix=".tmp", delete=False) as temporary:
                temporary_path = Path(temporary.name)
            with zipfile.ZipFile(temporary_path, 'w', zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(PLUGIN_MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2))
                for file_path in source_path.rglob("*"):
                    if file_path.is_file():
                        if not file_path.resolve().is_relative_to(source_path):
                            raise ValueError(f"Plugin source file is outside source_dir: {file_path}")
                        rel_path = file_path.relative_to(source_path).as_posix()
                        if rel_path != PLUGIN_MANIFEST and not PluginPacker._should_exclude(rel_path, exclude_files):
                            zf.write(file_path, rel_path)

            with zipfile.ZipFile(temporary_path) as zf:
                read_plugin_manifest(zf, plugin_type)
            os.replace(temporary_path, output_file)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

        return str(output_file)

    @staticmethod
    def _build_manifest(config_data: dict, plugin_type: PluginType) -> dict:
        """构建清单文件"""
        manifest = {
            "plugin_id": config_data["plugin_id"],
            "plugin_type": config_data["plugin_type"],
            "plugin_version": config_data.get("plugin_version", "1.0.0"),
            "sdk_major": SDK_MAJOR,
            "packed_at": datetime.now().isoformat(),
            "entry_point": config_data["entry_point"],
        }
        for field in ("supported_app_versions", "supported_game_versions"):
            if field in config_data:
                manifest[field] = config_data[field]

        if plugin_type == PluginType.GAME:
            manifest.update({
                "game_info": config_data.get("game_info", {}),
                "path_validation": config_data.get("path_validation", {}),
                "mod_parser": config_data.get("mod_parser", {}),
                "case_sensitive_id": config_data.get("case_sensitive_id", False),
                "default_settings": config_data.get("default_settings", {}),
                "custom_data": config_data.get("custom_data", {}),
                "detector_class": config_data.get("detector_class", "Detector"),
                "parser_class": config_data.get("parser_class", "Parser"),
            })
        else:
            manifest.update({
                "name": config_data.get("name", ""),
                "description": config_data.get("description", ""),
                "author": config_data.get("author", ""),
            })

        return manifest

    @staticmethod
    def _should_exclude(rel_path: str, exclude_patterns: List[str]) -> bool:
        """检查是否应该排除文件"""
        for pattern in exclude_patterns:
            if fnmatch.fnmatch(rel_path, pattern):
                return True
            if any(part.startswith('__pycache__') for part in Path(rel_path).parts):
                return True

        return False

    @staticmethod
    def unpack(vpkg_path: str, output_dir: str) -> bool:
        """解包插件
        
        Args:
            vpkg_path: 插件包路径
            output_dir: 输出目录
            
        Returns:
            是否成功
        """
        if not os.path.exists(vpkg_path):
            raise FileNotFoundError(f"Plugin package not found: {vpkg_path}")

        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(vpkg_path, 'r') as zf:
            zf.extractall(output_path)

        return True

    @staticmethod
    def verify(vpkg_path: str) -> dict:
        """验证插件包
        
        Returns:
            验证结果字典
        """
        result = {
            "valid": False,
            "plugin_id": "",
            "plugin_version": "",
            "errors": [],
            "files": []
        }

        if not os.path.exists(vpkg_path):
            result["errors"].append("File not found")
            return result

        if not vpkg_path.endswith(PLUGIN_EXTENSION):
            result["errors"].append(f"Invalid extension, expected {PLUGIN_EXTENSION}")
            return result

        try:
            with zipfile.ZipFile(vpkg_path, 'r') as zf:
                result["files"] = zf.namelist()

                manifest_data = read_plugin_manifest(zf)
                result["plugin_id"] = manifest_data.get("plugin_id", "")
                result["plugin_version"] = manifest_data.get("plugin_version", "")

                result["valid"] = True

        except zipfile.BadZipFile as e:
            logger.error(f"Invalid zip file: {vpkg_path}: {e}")
            result["errors"].append("Invalid zip file")
        except json.JSONDecodeError as e:
            logger.error(f"Invalid manifest JSON in {vpkg_path}: {e}")
            result["errors"].append("Invalid manifest JSON")
        except ValueError as e:
            result["errors"].append(str(e))
        except Exception as e:
            logger.error(f"Error verifying plugin {vpkg_path}: {e}", exc_info=True)
            result["errors"].append(str(e))

        return result


def pack_plugin(plugin_dir: str, output_dir: str = None, plugin_type: Optional[PluginType] = None) -> Optional[str]:
    """打包插件的便捷函数"""
    return PluginPacker.pack(plugin_dir, output_dir, plugin_type=plugin_type)


def verify_plugin(vpkg_path: str) -> dict:
    """验证插件的便捷函数"""
    return PluginPacker.verify(vpkg_path)
