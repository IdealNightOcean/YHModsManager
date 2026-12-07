from collections import defaultdict
from dataclasses import dataclass, field, replace
from functools import cache

from yh_mods_manager_sdk import Mod, ModIssueStatus, ModProfile

from .id_comparer import IdComparer


@dataclass(frozen=True)
class ProfileModReplacement:
    candidates: tuple[Mod, ...]
    same_identity: bool


@dataclass(frozen=True)
class ProfileImport:
    profile: ModProfile
    name: str
    available_name: str
    can_overwrite: bool
    game_mismatch: bool
    version_mismatch: bool
    missing_mods: list
    replacements: dict[str, ProfileModReplacement] = field(default_factory=dict)

    def with_replacements(self, selected: dict[str, str]) -> ModProfile:
        if not selected:
            return self.profile

        references = self.profile.mod_references.copy()
        for requested_id, replacement_id in selected.items():
            replacement = self.replacements.get(requested_id)
            if replacement is None:
                raise ValueError("Invalid Mod replacement")
            candidate = next((mod for mod in replacement.candidates if mod.id == replacement_id), None)
            if candidate is None:
                raise ValueError("Invalid Mod replacement")
            del references[requested_id]
            references[replacement_id] = candidate.to_reference()

        order = [selected.get(mod_id, mod_id) for mod_id in self.profile.mod_order]
        if len(set(order)) != len(order):
            raise ValueError("A Mod cannot replace multiple entries")
        return replace(self.profile, mod_order=order, mod_references=references)


def find_profile_replacements(
    profile: ModProfile, installed_mods: dict[str, Mod], case_sensitive: bool,
) -> dict[str, ProfileModReplacement]:
    missing_ids = [
        mod_id for mod_id in profile.mod_order
        if mod_id not in installed_mods and mod_id in profile.mod_references
    ]
    if not missing_ids:
        return {}
    comparer = IdComparer(case_sensitive=case_sensitive)
    reserved_ids = installed_mods.keys() & set(profile.mod_order)
    by_identity = defaultdict(list)
    by_original_id = defaultdict(list)
    for mod in installed_mods.values():
        if mod.id in reserved_ids or mod.has_issue(ModIssueStatus.INCOMPLETE):
            continue
        identity_key = mod.identity.key if mod.identity else (mod.original_id or mod.id,)
        by_identity[identity_key].append(mod)
        if mod.original_id:
            by_original_id[comparer.normalize_id(mod.original_id)].append(mod)

    @cache
    def replacement_for(key: tuple[str, ...] | str, same_identity: bool) -> ProfileModReplacement | None:
        groups = by_identity if same_identity else by_original_id
        mods = groups.get(key)
        return ProfileModReplacement(tuple(mods), same_identity) if mods else None

    replacements = {}
    for mod_id in missing_ids:
        reference = profile.mod_references[mod_id]
        identity = reference.get("identity")
        identity_key = identity.get("key") if isinstance(identity, dict) else None
        identity_matches = None
        if isinstance(identity_key, list) and identity_key and all(isinstance(part, str) for part in identity_key):
            identity_matches = replacement_for(tuple(identity_key), same_identity=True)
        if identity_matches:
            replacements[mod_id] = identity_matches
            continue
        original_id = reference.get("original_id")
        if isinstance(original_id, str) and original_id:
            candidates = replacement_for(comparer.normalize_id(original_id), same_identity=False)
            if candidates:
                replacements[mod_id] = candidates
    return replacements
