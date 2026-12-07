"""Keep plugin issue contributions separate until they are applied on the UI thread."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from weakref import ref

from yh_mods_manager_sdk import IssueReport, Mod, ModIssueStatus


_ALLOWED = frozenset({
    ModIssueStatus.VERSION_MISMATCH,
    ModIssueStatus.CUSTOM_STATIC_ERROR,
    ModIssueStatus.CUSTOM_STATIC_WARNING,
    ModIssueStatus.CUSTOM_DYNAMIC_ERROR,
    ModIssueStatus.CUSTOM_DYNAMIC_WARNING,
})


_IssueKey = tuple[str, ModIssueStatus]
_Source = tuple[str, str]


@dataclass(slots=True)
class _AppliedIssue:
    mod_ref: ref[Mod]
    owns_status: bool
    added_details: set[str]
    expected_details: set[str]


class PluginIssueStore:
    def __init__(self, translate: Callable[..., str] | None = None):
        self._sources: dict[_Source, dict[_IssueKey, tuple[IssueReport, ...]]] = {}
        self._applied: dict[_IssueKey, _AppliedIssue] = {}
        self._translate = translate

    def clear(self, mods: Mapping[str, Mod]) -> bool:
        self._sources.clear()
        return bool(self._applied) and self.sync(set(self._applied), mods)

    def retain_plugins(self, plugin_ids: Iterable[str], mods: Mapping[str, Mod]) -> bool:
        active = set(plugin_ids)
        dirty: set[_IssueKey] = set()
        for source in tuple(self._sources):
            if source[0] not in active:
                dirty.update(self._sources.pop(source))
        return bool(dirty) and self.sync(dirty, mods)

    def replace(self, results: Mapping[_Source, tuple[IssueReport, ...]], mods: Mapping[str, Mod]) -> bool:
        """Replace the supplied sources and report whether the catalog's issues changed."""
        pending = {source: reports for source, reports in results.items()
                   if reports or source in self._sources}
        if not pending:
            return False
        dirty: set[_IssueKey] = set()
        for source, reports in pending.items():
            grouped: dict[_IssueKey, dict[IssueReport, None]] = defaultdict(dict)
            for report in reports:
                if report.mod_id in mods and report.status in _ALLOWED:
                    grouped[report.mod_id, report.status][report] = None
            updated = {key: tuple(reports) for key, reports in grouped.items()}
            previous = self._sources.get(source, {})
            if updated:
                self._sources[source] = updated
            else:
                self._sources.pop(source, None)
            for key in previous.keys() | updated.keys():
                if previous.get(key) != updated.get(key) or not self._is_applied(key, mods[key[0]]):
                    dirty.add(key)
        return bool(dirty) and self.sync(dirty, mods)

    def _is_applied(self, key: _IssueKey, mod: Mod) -> bool:
        previous = self._applied.get(key)
        status = key[1]
        return (previous is not None and previous.mod_ref() is mod and status in mod.issue_status_set
                and previous.expected_details.issubset(mod.get_issue_details(status)))

    def sync(self, keys: set[_IssueKey], mods: Mapping[str, Mod]) -> bool:
        changed = False
        for key in keys:
            mod_id, status = key
            mod = mods.get(mod_id)
            previous = self._applied.pop(key, None)
            if mod is None:
                continue
            if previous is not None and previous.mod_ref() is not mod:
                previous = None

            existing = mod.get_issue_details(status)
            baseline = existing if previous is None else [
                detail for detail in existing if detail not in previous.added_details
            ]
            present = status in mod.issue_status_set
            owned = previous is not None and previous.owns_status
            reports = [report for source in self._sources.values() for report in source.get(key, ())]
            if reports:
                details = {}
                for report in reports:
                    message = report.details
                    if report.details_key and self._translate is not None:
                        message = (self._translate(report.details_key, *message),)
                    details.update(dict.fromkeys(message))
                known = set(baseline)
                added = [detail for detail in details if detail not in known]
                self._applied[key] = _AppliedIssue(ref(mod), owned or not present, set(added), set(details))
                if not present:
                    mod.add_issue(status)
                    changed = True
                resolved = [*baseline, *added]
            else:
                if present and owned:
                    mod.remove_issue(status)
                    changed = True
                resolved = baseline
            if resolved != existing:
                mod.set_issue_details(status, resolved)
                changed = True
        return changed
