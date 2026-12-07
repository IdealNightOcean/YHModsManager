import json
import logging
from bisect import bisect_left
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from yh_mods_manager_sdk import ModProfile
from utils.profile_serializer import ProfileSerializer
from .json_serializer import JsonSerializeManager

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProfileCheckpoint:
    name: str
    reason: str
    created_at: str
    path: Path
    game_id: str

    @property
    def profile(self) -> ModProfile:
        summary, data = _read_checkpoint(self.path, self.game_id)
        if summary != self:
            raise ValueError(f"Profile checkpoint changed: {self.path.name}")
        return ProfileSerializer.deserialize(data)


def _read_checkpoint(path: Path, game_id: str) -> tuple[ProfileCheckpoint, dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        profile = data.get("profile")
        fields = (data.get("name"), data.get("reason"), data.get("created_at"))
        if (isinstance(profile, dict) and profile.get("game_id") == game_id
                and all(isinstance(field, str) for field in fields)):
            return ProfileCheckpoint(*fields, path, game_id), profile
    raise ValueError(f"Invalid profile checkpoint: {path.name}")


def list_profile_checkpoints(directory: Path, game_id: str, limit: int) -> list[ProfileCheckpoint]:
    checkpoints = []
    for path in sorted(directory.glob("*.json"), reverse=True)[:limit]:
        try:
            checkpoint, _ = _read_checkpoint(path, game_id)
            checkpoints.append(checkpoint)
        except (OSError, ValueError):
            logger.warning("Invalid profile checkpoint %s", path.name)
    return checkpoints


def write_profile_checkpoint(directory: Path, game_id: str, name: str, reason: str,
                             profile: ModProfile, json_manager: JsonSerializeManager) -> Path | None:
    if profile.game_id and profile.game_id != game_id:
        return None
    try:
        serialized = ProfileSerializer.serialize(replace(profile, game_id=game_id))
    except ValueError:
        logger.exception("Cannot create profile checkpoint")
        return None
    created_at = datetime.now().isoformat(timespec="microseconds")
    path = directory / f"{created_at.replace(':', '')}-{uuid4().hex}.json"
    data = {"name": name, "reason": reason, "created_at": created_at, "profile": serialized}
    return path if json_manager.save_to_file(data, str(path), overwrite=False) else None


def prune_profile_checkpoints(directory: Path, limit: int) -> None:
    try:
        for path in sorted(directory.glob("*.json"), reverse=True)[limit:]:
            path.unlink(missing_ok=True)
    except OSError:
        logger.warning("Cannot prune profile checkpoints", exc_info=True)


@dataclass(frozen=True)
class ProfileChange:
    mod_id: str
    name: str
    previous_position: int | None
    next_position: int | None
    previous_version: str
    next_version: str
    order_changed: bool


def compare_profiles(before: ModProfile, after: ModProfile) -> list[ProfileChange]:
    before_positions = {mod_id: position for position, mod_id in enumerate(before.mod_order, 1)}
    after_positions = {mod_id: position for position, mod_id in enumerate(after.mod_order, 1)}
    common = before_positions.keys() & after_positions.keys()
    before_ranks = {mod_id: rank for rank, mod_id in enumerate(before_positions) if mod_id in common}
    shared_after = [mod_id for mod_id in after_positions if mod_id in common]
    stable = _stable_order(shared_after, before_ranks)
    changes = []
    for mod_id in dict.fromkeys([*after_positions, *before_positions]):
        previous = before.mod_references.get(mod_id, {})
        next_reference = after.mod_references.get(mod_id, {})
        previous_version = previous.get("version") or ""
        next_version = next_reference.get("version") or ""
        order_changed = mod_id in common and mod_id not in stable
        if mod_id in common and not order_changed and previous_version == next_version:
            continue
        changes.append(ProfileChange(
            mod_id, next_reference.get("name") or previous.get("name") or mod_id,
            before_positions.get(mod_id), after_positions.get(mod_id),
            previous_version, next_version, order_changed,
        ))
    return changes


def _stable_order(mod_ids: list[str], previous_ranks: dict[str, int]) -> set[str]:
    """Keep a longest common subsequence so displaced neighbors don't count as moves."""
    ends: list[int] = []
    end_indices: list[int] = []
    predecessors: list[int] = []
    for index, mod_id in enumerate(mod_ids):
        rank = previous_ranks[mod_id]
        slot = bisect_left(ends, rank)
        predecessors.append(end_indices[slot - 1] if slot else -1)
        if slot == len(ends):
            ends.append(rank)
            end_indices.append(index)
        else:
            ends[slot] = rank
            end_indices[slot] = index

    stable = set()
    index = end_indices[-1] if end_indices else -1
    while index != -1:
        stable.add(mod_ids[index])
        index = predecessors[index]
    return stable
