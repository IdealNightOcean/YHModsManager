from collections import defaultdict, deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import cache
from heapq import heapify, heappop, heappush
from typing import List, Dict, Tuple, Literal

from yh_mods_manager_sdk import Mod
from .dependency_conflicts import ConflictPairs
from .id_comparer import IdComparer
from .mod_types import LoadOrderViolation


class DependencyCycleError(ValueError):
    def __init__(self, cycle_path: List[str]):
        self.cycle_path = cycle_path
        super().__init__(f"Circular dependency: {' -> '.join(cycle_path)}")


@dataclass(frozen=True)
class DependencyRepair:
    order: list[str]
    choices: dict[str, tuple[str, ...]]
    missing: dict[str, list[str]]
    conflicts: ConflictPairs | None = None


class DependencyResolver:
    def __init__(self, mods: List[Mod], id_comparer: IdComparer):
        self.mods = {mod.id: mod for mod in mods}
        self.id_comparer = id_comparer
        self._dependents_by_reference: dict[str, set[str]] = defaultdict(set)
        for mod in self.mods.values():
            for reference in mod.depended_modules:
                self._dependents_by_reference[id_comparer.normalize_id(reference)].add(mod.id)

    def _enabled_reference_matches(self, reference: str, enabled_ids: set[str]) -> Iterator[str]:
        # Game references follow the adapter's case rules. Resolved catalog IDs are exact.
        return (mod_id for mod_id in self.id_comparer.iter_reference_matches(reference)
                if mod_id in enabled_ids)

    def _reference_lookup(self, enabled_ids: set[str] | None) -> Callable[[str], tuple[str, ...]]:
        @cache
        def matches(normalized_reference: str) -> tuple[str, ...]:
            if enabled_ids is None:
                return tuple(self.id_comparer.iter_reference_matches(normalized_reference))
            return tuple(self._enabled_reference_matches(normalized_reference, enabled_ids))

        return matches

    def get_required_dependents(self, mod_ids: Iterable[str]) -> set[str]:
        references = {self.id_comparer.normalize_id(reference)
                      for mod_id in mod_ids if (mod := self.mods.get(mod_id)) is not None
                      for reference in mod.reference_ids}
        dependents = set()
        for reference in references:
            dependents.update(self._dependents_by_reference.get(reference, ()))
        return dependents

    def get_required_dependencies(self, mod_id: str, enabled_ids: set[str] | None = None) -> list[str]:
        _, dependencies = next(self.iter_required_dependencies((mod_id,), enabled_ids))
        return dependencies

    def iter_required_dependencies(
        self, mod_ids: Iterable[str], enabled_ids: set[str] | None,
    ) -> Iterator[tuple[str, list[str]]]:
        """Reuse candidate lookups for this pass over the supplied Mod IDs."""
        matches = self._reference_lookup(enabled_ids)
        normalize = self.id_comparer.normalize_id
        for mod_id in mod_ids:
            mod = self.mods.get(mod_id)
            references = dict.fromkeys(map(normalize, mod.depended_modules)) if mod is not None else ()
            dependencies = dict.fromkeys(target for reference in references for target in matches(reference))
            yield mod_id, list(dependencies)

    @staticmethod
    def _iter_constraints(mod: Mod) -> Iterator[tuple[str, Literal["before", "after"], bool]]:
        groups = ((mod.depended_modules, "after", True),
                  (mod.load_before, "before", False),
                  (mod.load_after, "after", False))
        for references, relation, required in groups:
            for reference in references:
                yield reference, relation, required

    def _build_topological_graph(self, enabled_mods: List[str]):
        positions = {mod_id: index for index, mod_id in enumerate(enabled_mods)}
        if len(positions) != len(enabled_mods):
            raise ValueError("Invalid enabled Mod order")
        missing_deps: Dict[str, List[str]] = {}
        graph: list[set[int]] = [set() for _ in enabled_mods]
        in_degree = [0] * len(enabled_mods)
        references: dict[tuple[str, str], int | None] = {}

        def add_edge(before: int, after: int):
            if after not in graph[before]:
                graph[before].add(after)
                in_degree[after] += 1

        for index, mod_id in enumerate(enabled_mods):
            mod = self.mods.get(mod_id)
            if not mod:
                continue

            for reference, relation, required in self._iter_constraints(mod):
                key = (self.id_comparer.normalize_id(reference), relation)
                if key not in references:
                    candidates = [positions[target_id] for target_id in self.id_comparer.iter_reference_matches(reference)
                                  if target_id in positions]
                    target = candidates[0] if candidates else None
                    if len(candidates) > 1:
                        # One shared vertex represents all candidates for this direction.
                        target = len(graph)
                        graph.append(set())
                        in_degree.append(0)
                        for candidate in candidates:
                            if relation == "before":
                                add_edge(target, candidate)
                            else:
                                add_edge(candidate, target)
                    references[key] = target

                target = references[key]
                if target is None:
                    if required:
                        missing_deps.setdefault(mod_id, []).append(reference)
                elif relation == "before":
                    add_edge(index, target)
                else:
                    add_edge(target, index)

        return graph, in_degree, missing_deps

    @staticmethod
    def _find_cycle(graph: list[set[int]], in_degree: list[int]) -> list[int]:
        visited: set[int] = set()
        for root, degree in enumerate(in_degree):
            if not degree or root in visited:
                continue
            path = [root]
            positions = {root: 0}
            visited.add(root)
            stack = [iter(graph[root])]
            while stack:
                neighbor = next(stack[-1], None)
                if neighbor is None:
                    stack.pop()
                    del positions[path.pop()]
                elif neighbor in positions:
                    return path[positions[neighbor]:]
                elif in_degree[neighbor] and neighbor not in visited:
                    visited.add(neighbor)
                    positions[neighbor] = len(path)
                    path.append(neighbor)
                    stack.append(iter(graph[neighbor]))
        return []

    def topological_sort(self, enabled_mods: List[str]) -> Tuple[List[str], Dict[str, List[str]]]:
        """拓扑排序，优先处理已满足约束且在原顺序中靠前的 Mod。

        Returns:
            Tuple[sorted_mod_ids, missing_deps_map]
            missing_deps_map: {mod_id: [missing_dep_original_ids]}
        """
        graph, in_degree, missing_deps = self._build_topological_graph(enabled_mods)
        mod_count = len(enabled_mods)
        ready = [index for index in range(mod_count) if in_degree[index] == 0]
        heapify(ready)

        result = []

        while ready:
            current = heappop(ready)
            result.append(enabled_mods[current])

            # Release ready shared vertices before choosing the next real Mod.
            unlocked = [current]
            while unlocked:
                for neighbor in graph[unlocked.pop()]:
                    in_degree[neighbor] -= 1
                    if in_degree[neighbor] == 0:
                        if neighbor < mod_count:
                            heappush(ready, neighbor)
                        else:
                            unlocked.append(neighbor)

        if len(result) != mod_count:
            cycle = [enabled_mods[index] for index in self._find_cycle(graph, in_degree) if index < mod_count]
            if cycle:
                raise DependencyCycleError(cycle + cycle[:1])
            raise ValueError("Invalid enabled Mod order")

        return result, missing_deps

    def iter_missing_dependencies(
        self, mod_ids: Iterable[str], enabled_ids: set[str],
    ) -> Iterator[tuple[str, list[str]]]:
        available: dict[str, bool] = {}
        for mod_id in mod_ids:
            missing = []
            for reference in self.mods[mod_id].depended_modules:
                key = self.id_comparer.normalize_id(reference)
                if key not in available:
                    available[key] = next(self._enabled_reference_matches(reference, enabled_ids), None) is not None
                if not available[key]:
                    missing.append(reference)
            yield mod_id, missing

    def plan_repair(self, enabled_order: list[str], selections: dict[str, str]) -> DependencyRepair:
        order = list(enabled_order)
        enabled = set(order)
        normalize = self.id_comparer.normalize_id
        provided = {normalize(reference) for mod_id in enabled for reference in self.mods[mod_id].reference_ids}
        pending = deque(order)
        choices = {}
        while pending:
            mod_id = pending.popleft()
            for reference in self.mods[mod_id].depended_modules:
                key = normalize(reference)
                if key in provided or key in choices:
                    continue
                candidates = tuple(self.id_comparer.iter_reference_matches(reference))
                if not candidates:
                    continue
                selected = selections.get(key)
                if len(candidates) == 1:
                    selected = candidates[0]
                if selected in candidates:
                    enabled.add(selected)
                    provided.update(normalize(ref) for ref in self.mods[selected].reference_ids)
                    order.append(selected)
                    pending.append(selected)
                else:
                    choices[key] = candidates

        choices = {key: candidates for key, candidates in choices.items() if key not in provided}
        if choices:
            return DependencyRepair(order, choices, {})

        violations, missing = self.validate(order)
        if violations:
            order, _ = self.topological_sort(order)
        added = enabled.difference(enabled_order)
        conflicts = self._find_new_conflicts(order, enabled, added) if added else None
        return DependencyRepair(order, choices, missing, conflicts)

    def _find_new_conflicts(
        self, order: list[str], enabled: set[str], added: set[str],
    ) -> ConflictPairs:
        match_enabled = self._reference_lookup(enabled)
        match_added = self._reference_lookup(added)
        normalize = self.id_comparer.normalize_id
        targets_by_group: list[tuple[str, ...]] = []
        group_by_targets: dict[tuple[str, ...], int] = {}

        @cache
        def group_for(is_added: bool, references: tuple[str, ...]) -> int | None:
            matches = match_enabled if is_added else match_added
            targets = tuple(dict.fromkeys(target for reference in references for target in matches(reference)))
            if not targets:
                return None
            group = group_by_targets.get(targets)
            if group is None:
                group = len(targets_by_group)
                group_by_targets[targets] = group
                targets_by_group.append(targets)
            return group

        source_groups = {}
        for mod_id in order:
            references = tuple(dict.fromkeys(map(normalize, self.mods[mod_id].incompatible_modules)))
            if references and (group := group_for(mod_id in added, references)) is not None:
                source_groups[mod_id] = group
        return ConflictPairs(source_groups, targets_by_group)

    def disable_impacts(self, enabled_order: list[str], removing: Iterable[str]) -> dict[str, list[str]]:
        enabled = set(enabled_order)
        removed = enabled.intersection(removing)
        remaining = enabled - removed
        removed_references = {
            self.id_comparer.normalize_id(reference)
            for mod_id in removed if (mod := self.mods.get(mod_id)) is not None
            for reference in mod.reference_ids
        }
        lost_references = set()
        affected = set()
        for reference in removed_references:
            dependents = remaining.intersection(self._dependents_by_reference.get(reference, ()))
            if dependents and next(self._enabled_reference_matches(reference, remaining), None) is None:
                lost_references.add(reference)
                affected.update(dependents)
        if not affected:
            return {}
        return {
            mod_id: [ref for ref in self.mods[mod_id].depended_modules
                     if self.id_comparer.normalize_id(ref) in lost_references]
            for mod_id in enabled_order if mod_id in affected
        }

    def validate(self, ordered_mods: Sequence[str]) -> tuple[list[LoadOrderViolation], dict[str, list[str]]]:
        errors = []
        missing_deps = {}
        mod_positions = {mod_id: i for i, mod_id in enumerate(ordered_mods)}
        bounds: dict[str, tuple[int, int] | None] = {}

        for i, mod_id in enumerate(ordered_mods):
            mod = self.mods.get(mod_id)
            if not mod:
                continue

            violated = set()
            for reference, relation, required in self._iter_constraints(mod):
                key = self.id_comparer.normalize_id(reference)
                if key not in bounds:
                    positions = [mod_positions[target_id] for target_id in self.id_comparer.iter_reference_matches(reference)
                                 if target_id in mod_positions]
                    bounds[key] = (min(positions), max(positions)) if positions else None
                match = bounds[key]
                if match is None:
                    if required:
                        missing_deps.setdefault(mod_id, []).append(reference)
                    continue
                first, last = match
                ordered = i < first if relation == "before" else last < i
                if not ordered and (reference, relation) not in violated:
                    violated.add((reference, relation))
                    errors.append(LoadOrderViolation(mod_id, mod.name, reference, relation))

        return errors, missing_deps
