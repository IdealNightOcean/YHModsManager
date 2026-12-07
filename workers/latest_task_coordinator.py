"""Run one worker at a time and retain only the latest requested task."""

from PyQt6.QtCore import QObject, pyqtSignal


class LatestTaskCoordinator(QObject):
    progress = pyqtSignal(int, int)
    idle = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker = None
        self._pending = None
        self._generation = 0
        self._closing = False

    @property
    def is_idle(self) -> bool:
        return self._worker is None and self._pending is None

    def _submit(self, request) -> None:
        if self._closing:
            return
        self._generation += 1
        self._pending = (self._generation, request)
        if self._worker is None:
            self._start_pending()
        else:
            self._worker.cancel()

    def invalidate(self) -> None:
        self._generation += 1
        self._pending = None
        if self._worker is not None:
            self._worker.cancel()

    def shutdown(self) -> None:
        self._closing = True
        self.invalidate()

    def _start_pending(self) -> None:
        generation, request = self._pending
        self._pending = None
        worker = self._create_worker(request, generation)
        worker.setParent(self)
        self._worker = worker
        worker.progress.connect(lambda done, total: self._emit_current(generation, self.progress, done, total))
        worker.finished.connect(lambda: self._worker_finished(worker))
        worker.start()

    def _create_worker(self, request, generation: int):
        raise NotImplementedError

    def _emit_current(self, generation: int, signal, *args) -> None:
        if generation == self._generation and not self._closing:
            signal.emit(*args)

    def _worker_finished(self, worker) -> None:
        if self._worker is not worker:
            return
        self._worker = None
        worker.deleteLater()
        if self._pending is None:
            self.idle.emit()
        else:
            self._start_pending()
