"""Run plugin analyzers with one shared snapshot and a one-slot latest-wins queue."""

import logging
from dataclasses import dataclass, replace
from itertools import islice
from threading import Event

from PyQt6.QtCore import QThread, pyqtSignal

from workers.latest_task_coordinator import LatestTaskCoordinator
from yh_mods_manager_sdk import AnalysisInput, BackgroundAnalyzer, IssueReport, ModIssueStatus, TaskContext

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AnalysisRequest:
    data: AnalysisInput
    analyzers: tuple[tuple[str, BackgroundAnalyzer], ...]
    include_static: bool


class _AnalysisWorker(QThread):
    results_ready = pyqtSignal(object, object, object)
    progress = pyqtSignal(int, int)

    def __init__(self, request: AnalysisRequest):
        super().__init__()
        self.request = request
        self._cancelled = Event()

    def cancel(self) -> None:
        self._cancelled.set()

    @staticmethod
    def _valid_report(report: object) -> bool:
        return (
            isinstance(report, IssueReport)
            and isinstance(report.mod_id, str)
            and isinstance(report.status, ModIssueStatus)
            and isinstance(report.details, (list, tuple))
            and all(isinstance(detail, str) for detail in report.details)
            and (report.details_key is None or isinstance(report.details_key, str))
        )

    def run(self) -> None:
        request = self.request
        self.request = None
        results = {}
        failures = {}
        total = len(request.analyzers) * (2 if request.include_static else 1)
        done = 0
        max_reports = max(100, 2 * len(request.data.base.mods))
        for plugin_id, analyzer in request.analyzers:
            for mode in (("static", "dynamic") if request.include_static else ("dynamic",)):
                if self._cancelled.is_set():
                    return
                last_percent = -1

                def report_progress(count, maximum):
                    nonlocal last_percent
                    if maximum <= 0:
                        return
                    percent = max(0, min(99, 100 * count // maximum))
                    if percent > last_percent:
                        last_percent = percent
                        self.progress.emit(done * 100 + percent, total * 100)

                task = TaskContext(self._cancelled, report_progress)
                try:
                    method = analyzer.analyze_static if mode == "static" else analyzer.analyze_dynamic
                    reports = tuple(islice(method(request.data, task), max_reports + 1))
                    if len(reports) > max_reports:
                        raise ValueError(f"Too many issue reports ({len(reports)} > {max_reports})")
                    if not all(self._valid_report(report) for report in reports):
                        raise TypeError("Analyzer returned an invalid IssueReport")
                    results[(plugin_id, mode)] = tuple(
                        report if isinstance(report.details, tuple) else replace(report, details=tuple(report.details))
                        for report in reports
                    )
                except (Exception, SystemExit) as exc:
                    logger.error("Plugin analysis failed: %s/%s: %s", plugin_id, mode, exc, exc_info=True)
                    results[(plugin_id, mode)] = ()
                    failures[(plugin_id, mode)] = str(exc)
                done += 1
                self.progress.emit(done * 100, total * 100)
        if not self._cancelled.is_set():
            self.results_ready.emit(request, results, failures)


class PluginAnalysisCoordinator(LatestTaskCoordinator):
    results_ready = pyqtSignal(object, object, object)

    def request(self, request: AnalysisRequest) -> None:
        self._submit(request)

    def _create_worker(self, request: AnalysisRequest, generation: int) -> _AnalysisWorker:
        worker = _AnalysisWorker(request)
        worker.results_ready.connect(
            lambda job, results, failures: self._emit_current(generation, self.results_ready, job, results, failures)
        )
        return worker
