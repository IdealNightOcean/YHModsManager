"""Convert Mod metadata to JSON objects and plugin manifests to SDK models."""

from yh_mods_manager_sdk import GameInfo, ModCustomMeta, ModParserConfig, PathValidation, PluginConfig


class ModCustomMetaSerializer:
    @staticmethod
    def serialize(obj: ModCustomMeta) -> dict:
        return {
            "tags": sorted(obj.tags or ()),
            "custom_color": obj.custom_color,
            "custom_name": obj.custom_name,
            "note": obj.note,
            "ignored_issue_names": sorted(issue.name for issue in obj.ignored_issues_set if issue.name),
        }

    @staticmethod
    def parse_fields(entry: object) -> dict | None:
        if not isinstance(entry, dict):
            return None
        fields = {}
        for key in ("tags", "ignored_issue_names"):
            if key in entry:
                value = entry[key]
                if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                    return None
                fields[key] = value
        for key in ("custom_color", "custom_name", "note"):
            if key in entry:
                value = entry[key]
                if value is not None and not isinstance(value, str):
                    return None
                fields[key] = value
        return fields or None


class PluginConfigSerializer:
    @staticmethod
    def deserialize(data: dict) -> PluginConfig:
        game_info_data = data.get("game_info", {})
        path_validation_data = data.get("path_validation", {})
        mod_parser_data = data.get("mod_parser", {})

        return PluginConfig(
            plugin_id=data["plugin_id"],
            plugin_version=data.get("plugin_version", "1.0.0"),
            supported_app_versions=data.get("supported_app_versions", []),
            supported_game_versions=data.get("supported_game_versions", []),
            name=data.get("name", ""),
            description=data.get("description", ""),
            author=data.get("author", ""),
            case_sensitive_id=data.get("case_sensitive_id", False),
            game_info=GameInfo(
                game_id=game_info_data.get("game_id", ""),
                default_name=game_info_data.get("default_name", ""),
                version=game_info_data.get("version", ""),
                description=game_info_data.get("description", ""),
                icon=game_info_data.get("icon", ""),
                author=game_info_data.get("author", ""),
                website=game_info_data.get("website", ""),
                steam_app_id=game_info_data.get("steam_app_id", "")
            ),
            path_validation=PathValidation.from_config(path_validation_data),
            mod_parser=ModParserConfig(
                game_core_folder=mod_parser_data.get("game_core_folder", ""),
                local_mods_folder=mod_parser_data.get("local_mods_folder", ""),
                game_core_id=mod_parser_data.get("game_core_id", ""),
                game_dlc_ids=mod_parser_data.get("game_dlc_ids", []),
                mod_metadata_file=mod_parser_data.get("mod_metadata_file", "")
            ),
            default_settings=data.get("default_settings", {}),
            custom_data=data.get("custom_data", {}),
        )
