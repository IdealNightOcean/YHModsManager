from copy import deepcopy
from datetime import datetime
from typing import Optional, Callable

from yh_mods_manager_sdk import ModIdentity, ModProfile, ModSource


class ProfileSerializer:
    FORMAT_VERSION = 2

    @staticmethod
    def serialize(profile: ModProfile, get_mod_by_id: Optional[Callable] = None) -> dict:
        if not isinstance(profile.game_options, dict):
            raise ValueError("game_options must be an object")
        references = {}
        for mod_id in profile.mod_order:
            mod = get_mod_by_id(mod_id) if get_mod_by_id else None
            record = mod.to_reference() if mod else profile.mod_references.get(mod_id)
            if record is None:
                raise ValueError(f"Missing structured reference for Mod: {mod_id}")
            ProfileSerializer._add_reference(references, record)
        return {
            "format_version": ProfileSerializer.FORMAT_VERSION,
            "description": profile.description,
            "game_id": profile.game_id,
            "game_version": profile.game_version,
            "created_at": profile.created_at,
            "modified_at": profile.modified_at,
            "mod_order": list(references.values()),
            "game_options": deepcopy(profile.game_options),
        }

    @staticmethod
    def deserialize(data: dict) -> ModProfile:
        if not isinstance(data, dict) or data.get("format_version") != ProfileSerializer.FORMAT_VERSION:
            raise ValueError("Unsupported profile format; export a new profile using the current version.")
        records = data.get("mod_order", [])
        if not isinstance(records, list):
            raise ValueError("mod_order must be a list")
        options = data.get("game_options", {})
        if not isinstance(options, dict):
            raise ValueError("game_options must be an object")
        references = {}
        for record in records:
            ProfileSerializer._add_reference(references, record)
        return ModProfile(
            description=data.get("description", ""),
            game_id=data.get("game_id", ""),
            game_version=data.get("game_version", ""),
            created_at=data.get("created_at", datetime.now().isoformat()),
            modified_at=data.get("modified_at", datetime.now().isoformat()),
            mod_order=list(references),
            mod_references=references,
            game_options=deepcopy(options),
        )

    @staticmethod
    def deserialize_saved(data: object) -> tuple[str, ModProfile]:
        name = data.get("profile_name") if isinstance(data, dict) else None
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Saved profile requires a profile_name")
        return name, ProfileSerializer.deserialize(data)

    @staticmethod
    def _add_reference(references: dict[str, dict], record: dict) -> None:
        if not isinstance(record, dict) or not isinstance(mod_id := record.get("id"), str) or not mod_id:
            raise ValueError("Each Mod reference requires an id")
        if mod_id in references:
            raise ValueError("Duplicate Mod reference in profile")
        ModSource.from_dict(record.get("source"))
        identity = record.get("identity")
        key = identity.get("key") if isinstance(identity, dict) else None
        if not isinstance(key, list):
            raise ValueError("Each Mod reference requires a structured identity key")
        ModIdentity(tuple(key))
        references[mod_id] = dict(record)

    @staticmethod
    def missing_mods(profile: ModProfile, valid_ids: set) -> list:
        missing = []
        for mod_id in profile.mod_order:
            if mod_id in valid_ids:
                continue
            record = profile.mod_references.get(mod_id, {})
            missing.append({
                "id": record.get("original_id") or mod_id,
                "display_name": record.get("name") or record.get("original_id") or mod_id,
                "source": record.get("source"),
            })
        return missing
