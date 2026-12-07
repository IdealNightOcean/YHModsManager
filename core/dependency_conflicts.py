"""Index unique conflict pairs without expanding repeated target lists."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class _ConflictBlock:
    source: str
    targets: tuple[str, ...]
    earlier_groups: frozenset[int]


class ConflictPairs:
    def __init__(self, source_groups: dict[str, int], targets_by_group: list[tuple[str, ...]]):
        self._source_groups = source_groups
        self._positions = {source: index for index, source in enumerate(source_groups)}
        self._blocks: list[_ConflictBlock] = []
        self._ends: list[int] = []
        self._cached_block: _ConflictBlock | None = None
        self._cached_targets: tuple[str, ...] = ()

        incoming: dict[str, list[int]] = defaultdict(list)
        positions_by_group: list[dict[int, list[int]]] = []
        for group, targets in enumerate(targets_by_group):
            positions: dict[int, list[int]] = defaultdict(list)
            for target in targets:
                if target in source_groups:
                    incoming[target].append(group)
                    positions[source_groups[target]].append(self._positions[target])
            for indexes in positions.values():
                indexes.sort()
            positions_by_group.append(positions)

        total = 0
        no_earlier_groups = frozenset()
        for source, group in source_groups.items():
            targets = targets_by_group[group]
            positions = positions_by_group[group]
            duplicates = 0
            earlier_groups = set()
            # If both endpoints declared the conflict, keep its first occurrence.
            for other in incoming.get(source, ()):
                count = bisect_left(positions.get(other, ()), self._positions[source])
                if count:
                    duplicates += count
                    earlier_groups.add(other)
            if duplicates < len(targets):
                total += len(targets) - duplicates
                self._ends.append(total)
                groups = frozenset(earlier_groups) if earlier_groups else no_earlier_groups
                self._blocks.append(_ConflictBlock(source, targets, groups))

    def __len__(self) -> int:
        return self._ends[-1] if self._ends else 0

    def _targets(self, block: _ConflictBlock) -> Iterator[str]:
        if not block.earlier_groups:
            yield from block.targets
            return
        cutoff = self._positions[block.source]
        for target in block.targets:
            if (self._source_groups.get(target) not in block.earlier_groups
                    or self._positions[target] >= cutoff):
                yield target

    @staticmethod
    def _pair(source: str, target: str) -> tuple[str, str]:
        return (source, target) if source <= target else (target, source)

    def __iter__(self) -> Iterator[tuple[str, str]]:
        for block in self._blocks:
            for target in self._targets(block):
                yield self._pair(block.source, target)

    def pair_at(self, row: int) -> tuple[str, str]:
        if not 0 <= row < len(self):
            raise IndexError(row)
        index = bisect_right(self._ends, row)
        block = self._blocks[index]
        offset = row - (self._ends[index - 1] if index else 0)
        targets = block.targets
        if block.earlier_groups:
            if self._cached_block is not block:
                self._cached_targets = tuple(self._targets(block))
                self._cached_block = block
            targets = self._cached_targets
        return self._pair(block.source, targets[offset])
