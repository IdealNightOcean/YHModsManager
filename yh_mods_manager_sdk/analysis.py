"""Small, immutable inputs and bounded outputs for background plugin analysis."""

from dataclasses import dataclass
from functools import cache
from threading import Event
from types import MappingProxyType
from typing import Callable, Hashable, Mapping, Protocol

from .enum_types import ModIssueStatus
from .mod import Mod
from .identity import ModIdentity
from .source import ModSource


@dataclass(frozen=True, slots=True)
class ModSnapshot:
    id: str
    original_id: str
    name: str
    version: str
    path: str
    supported_versions: tuple[str, ...]
    depended_modules: tuple[str, ...]
    load_before: tuple[str, ...]
    load_after: tuple[str, ...]
    identity: ModIdentity | None = None
    source: ModSource = ModSource()

    @property
    def reference_ids(self) -> tuple[str, ...]:
        if self.identity is not None and self.identity.reference_ids is not None:
            return self.identity.reference_ids
        return (self.original_id,)

    @classmethod
    def from_mod(cls, mod: Mod) -> "ModSnapshot":
        return cls(
            mod.id, mod.original_id, mod.name, mod.version, mod.path,
            tuple(mod.supported_versions), tuple(mod.depended_modules),
            tuple(mod.load_before), tuple(mod.load_after), mod.identity, mod.source,
        )


@dataclass(frozen=True)
class ScanSnapshot:
    __slots__ = ("game_id", "game_version", "mods", "id_index", "__weakref__")

    game_id: str
    game_version: str
    mods: tuple[ModSnapshot, ...]
    id_index: Mapping[str, int]

    @classmethod
    def from_mods(cls, game_id: str, game_version: str, mods: list[Mod]) -> "ScanSnapshot":
        snapshots = tuple(ModSnapshot.from_mod(mod) for mod in mods)
        return cls(game_id, game_version, snapshots,
                   MappingProxyType({mod.id: index for index, mod in enumerate(snapshots)}))


@dataclass(frozen=True, slots=True)
class AnalysisInput:
    revision: int
    base: ScanSnapshot
    enabled_order: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class IssueReport:
    mod_id: str
    status: ModIssueStatus
    details: tuple[str, ...] = ()
    details_key: str | None = None


class TaskContext:
    """No QObject or manager reference crosses the worker boundary."""

    def __init__(self, cancelled: Event, progress: Callable[[int, int], None]):
        self._cancelled = cancelled
        self._progress = progress

    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()

    def report_progress(self, done: int, total: int) -> None:
        if not self.is_cancelled():
            self._progress(done, total)


class BackgroundAnalyzer(Protocol):
    def analyze_static(self, data: AnalysisInput, task: TaskContext) -> tuple[IssueReport, ...]: ...

    def analyze_dynamic(self, data: AnalysisInput, task: TaskContext) -> tuple[IssueReport, ...]: ...


class VersionCompatibilityAnalyzer:
    """Report mismatches using the version rule supplied by a plugin."""

    def __init__(
        self, version_key: Callable[[str], Hashable] | None = None, *,
        matches_version: Callable[[str, str], bool] | None = None,
    ):
        if matches_version is None and version_key is not None:
            self._matches_version = lambda game, supported: version_key(game) == version_key(supported)
        elif matches_version is not None and version_key is None:
            self._matches_version = matches_version
        else:
            raise TypeError("Supply exactly one of version_key or matches_version")

    def analyze_static(self, data: AnalysisInput, task: TaskContext) -> tuple[IssueReport, ...]:
        game_version = data.base.game_version.strip()
        if not game_version:
            return ()

        @cache
        def matches(supported_version: str) -> bool:
            return self._matches_version(game_version, supported_version)

        reports = []
        for mod in data.base.mods:
            if task.is_cancelled():
                return ()
            versions = map(str.strip, mod.supported_versions)
            supported = dict.fromkeys(version for version in versions if version)
            if supported and not any(map(matches, supported)):
                reports.append(IssueReport(
                    mod.id, ModIssueStatus.VERSION_MISMATCH, (", ".join(supported),),
                    details_key="supported_versions"
                ))
        return tuple(reports)

    def analyze_dynamic(self, data: AnalysisInput, task: TaskContext) -> tuple[IssueReport, ...]:
        return ()
