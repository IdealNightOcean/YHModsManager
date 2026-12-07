"""Serialize scans and discard results invalidated by a newer request."""

from PyQt6.QtCore import pyqtSignal

from workers.latest_task_coordinator import LatestTaskCoordinator
from workers.scan_worker import ScanWorker
from yh_mods_manager_sdk import GameAdapter, GamePaths, I18nProtocol


class ScanCoordinator(LatestTaskCoordinator):
    results_ready = pyqtSignal(object, object)
    error = pyqtSignal(object, str)

    def request_scan(self, adapter: GameAdapter, paths: GamePaths, context: object, *,
                     i18n: I18nProtocol | None = None) -> None:
        self._submit((adapter, paths.with_paths(), context, i18n))

    def _create_worker(self, request, generation: int) -> ScanWorker:
        adapter, paths, context, i18n = request
        worker = ScanWorker(adapter, paths, i18n)
        worker.results_ready.connect(lambda result: self._emit_current(generation, self.results_ready, context, result))
        worker.error.connect(lambda message: self._emit_current(generation, self.error, context, message))
        return worker
