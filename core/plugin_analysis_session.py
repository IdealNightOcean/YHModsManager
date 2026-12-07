"""Apply background plugin diagnostics to the current game and Mod catalog."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PyQt6.QtCore import QObject, pyqtSignal

from workers.plugin_analysis_coordinator import AnalysisRequest, PluginAnalysisCoordinator
from yh_mods_manager_sdk import AnalysisInput, ScanSnapshot

from .plugin_issue_store import PluginIssueStore

if TYPE_CHECKING:
    from yh_mods_manager_sdk import FeaturePlugin, GameAdapter

    from .dependency_resolver import DependencyResolver
    from .game_session import GameSession, SessionToken
    from .mod_service import ModService

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _Catalog:
    token: SessionToken
    resolver: DependencyResolver | None
    snapshot: ScanSnapshot


@dataclass(frozen=True, slots=True)
class _AnalysisRun:
    request: AnalysisRequest
    providers: tuple[GameAdapter | FeaturePlugin, ...]


class PluginAnalysisSession(QObject):
    progress = pyqtSignal(int, int)
    busy_changed = pyqtSignal(bool)
    issues_changed = pyqtSignal()
    reports_applied = pyqtSignal(object)
    idle = pyqtSignal()

    def __init__(self, game: GameSession, mods: ModService, translate: Callable[..., str], parent=None):
        super().__init__(parent)
        self._game = game
        self._mods = mods
        self._issues = PluginIssueStore(translate)
        self._coordinator = PluginAnalysisCoordinator(self)
        self._coordinator.progress.connect(self.progress)
        self._coordinator.results_ready.connect(self._apply_results)
        self._coordinator.idle.connect(self.idle)
        self._catalog: _Catalog | None = None
        self._run: _AnalysisRun | None = None
        self._static_providers: tuple[GameAdapter | FeaturePlugin, ...] = ()
        self._revision = 0
        self._closed = False

    @property
    def is_idle(self) -> bool:
        return self._coordinator.is_idle

    def set_catalog(self, game_version: str) -> None:
        if not self._closed:
            self._capture_catalog(game_version)

    def _capture_catalog(self, game_version: str) -> _Catalog:
        token = self._game.token
        resolver = self._mods.resolver
        snapshot = ScanSnapshot.from_mods(token.game_id, game_version, self._mods.all_mods)
        catalog = _Catalog(token, resolver, snapshot)
        self._replace_catalog(catalog)
        return catalog

    def request_analysis(self, providers: Iterable[GameAdapter | FeaturePlugin]) -> bool:
        catalog = self._catalog
        if self._closed or catalog is None or catalog.token != self._game.token:
            return False

        if catalog.resolver is not self._mods.resolver:
            catalog = self._capture_catalog(catalog.snapshot.game_version)
        analyzers = []
        active_providers = []
        for provider in providers:
            try:
                analyzer = provider.create_background_analyzer()
                if analyzer is not None:
                    analyzers.append((provider.PLUGIN_ID, analyzer))
                    active_providers.append(provider)
            except (Exception, SystemExit):
                logger.exception("Cannot create analyzer for plugin %s", provider.PLUGIN_ID)

        if not self._is_current(catalog):
            return False
        plugin_ids = tuple(plugin_id for plugin_id, _ in analyzers)
        changed = self._issues.retain_plugins(plugin_ids, catalog.resolver.mods if catalog.resolver is not None else {})
        if not analyzers:
            self._static_providers = ()
            self._cancel_request()
        else:
            # Static reports belong to these provider instances and this catalog.
            include_static = len(self._static_providers) != len(active_providers) or any(
                previous is not current for previous, current in zip(self._static_providers, active_providers)
            )
            if include_static:
                self._static_providers = ()
            self._revision += 1
            enabled_order, _ = self._mods.manager.order_snapshot()
            data = AnalysisInput(self._revision, catalog.snapshot, enabled_order)
            request = AnalysisRequest(data, tuple(analyzers), include_static)
            was_busy = self._run is not None
            self._run = _AnalysisRun(request, tuple(active_providers))
            self._coordinator.request(request)
            self.progress.emit(0, 0)
            if not was_busy:
                self.busy_changed.emit(True)
        if changed:
            self._notify_issues_changed()
        return bool(analyzers)

    def invalidate(self) -> None:
        self._replace_catalog(None)

    def _replace_catalog(self, catalog: _Catalog | None) -> None:
        self._catalog = catalog
        self._static_providers = ()
        resolver = self._mods.resolver
        changed = self._issues.clear(resolver.mods if resolver is not None else {})
        self._cancel_request()
        if changed:
            self._notify_issues_changed()

    def _cancel_request(self) -> None:
        self._coordinator.invalidate()
        self._finish_request()

    def shutdown(self) -> None:
        self._closed = True
        self._catalog = None
        self._static_providers = ()
        self._coordinator.shutdown()
        self._finish_request()

    def _is_current(self, catalog: _Catalog) -> bool:
        return (not self._closed and self._catalog is catalog and catalog.token == self._game.token
                and catalog.resolver is self._mods.resolver)

    def _finish_request(self) -> None:
        if self._run is not None:
            self._run = None
            self.busy_changed.emit(False)

    def _apply_results(self, request: AnalysisRequest, results, failures) -> None:
        run = self._run
        if run is None or request is not run.request:
            return
        catalog = self._catalog
        enabled_order, _ = self._mods.manager.order_snapshot()
        if (catalog is None or not self._is_current(catalog)
                or request.data.enabled_order != enabled_order):
            self._finish_request()
            return

        if request.include_static and not any(mode == "static" for _, mode in failures):
            self._static_providers = run.providers
        changed = self._issues.replace(results, catalog.resolver.mods if catalog.resolver is not None else {})
        self._finish_request()
        if changed:
            self._notify_issues_changed()
        self.reports_applied.emit(failures)

    def _notify_issues_changed(self):
        self._mods.manager.mark_content_changed()
        self.issues_changed.emit()
