"""Structured provenance, independent of game identifiers and Mod categories."""

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class ModSource:
    type: str = "local"
    provider: str = ""
    item_id: Optional[str] = None

    def __post_init__(self):
        if not isinstance(self.type, str) or not self.type:
            raise ValueError("source.type must be a non-empty string")
        if not isinstance(self.provider, str):
            raise ValueError("source.provider must be a string")
        if self.item_id is not None and (not isinstance(self.item_id, str) or not self.item_id):
            raise ValueError("source.item_id must be null or a non-empty string")

    @property
    def is_steam_workshop(self) -> bool:
        return self.type == "workshop" and self.provider == "steam" and bool(self.item_id)

    def to_dict(self) -> dict:
        return {"type": self.type, "provider": self.provider, "item_id": self.item_id}

    @classmethod
    def from_dict(cls, value: dict) -> "ModSource":
        if not isinstance(value, dict) or "type" not in value:
            raise ValueError("A structured source object is required")
        return cls(value["type"], value.get("provider", ""), value.get("item_id"))
