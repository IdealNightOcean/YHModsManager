"""Optional, game-defined Mod identities; independent of metadata file formats."""

from dataclasses import dataclass
import json
import hashlib
from typing import Optional, Tuple

from .source import ModSource


@dataclass(frozen=True)
class ModIdentity:
    """Stable key components for one Mod within a game and a source type.

    Plugins choose the components and their normalization. Do not use a release
    version or installation path unless the game treats it as part of identity.
    ``reference_ids=None`` keeps original_id as the dependency reference;
    an explicit tuple replaces it (and may include several game-defined aliases).
    Internal IDs are opaque; game configuration writers must use game metadata.
    """

    key: Tuple[str, ...]
    reference_ids: Optional[Tuple[str, ...]] = None

    def __post_init__(self):
        if not isinstance(self.key, tuple) or not self.key:
            raise ValueError("ModIdentity.key must be a non-empty tuple of strings")
        if any(not isinstance(part, str) or not part for part in self.key):
            raise ValueError("ModIdentity.key components must be non-empty strings")
        if self.reference_ids is not None:
            if not isinstance(self.reference_ids, tuple) or any(
                    not isinstance(ref, str) or not ref for ref in self.reference_ids):
                raise ValueError("ModIdentity.reference_ids must be a tuple of non-empty strings")
    def to_mod_id(self, source: ModSource) -> str:
        """Stable opaque ID; provenance is read exclusively from Mod.source."""
        if not isinstance(source, ModSource):
            raise TypeError("to_mod_id requires a ModSource")
        payload = [self.key, source.type, source.provider, source.item_id]
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return "mod-v2:" + hashlib.sha256(encoded).hexdigest()
