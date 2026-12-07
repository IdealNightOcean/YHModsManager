"""Run one blocking task without touching widgets from the worker thread."""

import logging
from threading import Event
from typing import Callable, Any

from PyQt6.QtCore import QThread

logger = logging.getLogger(__name__)


class BackgroundTaskWorker(QThread):
    def __init__(self, task: Callable[[], Any], parent=None):
        super().__init__(parent)
        self._task: Callable[[], Any] | None = task
        self._cancelled = Event()
        self._result: Any = None
        self._error: str | None = None

    def cancel(self) -> None:
        self._cancelled.set()

    def is_cancelled(self) -> bool:
        return self._cancelled.is_set()

    def result(self) -> Any:
        """Read the task outcome after completion."""
        if self.is_cancelled():
            return None
        if self._error is not None:
            raise OSError(self._error)
        return self._result

    def run(self) -> None:
        task, self._task = self._task, None
        if task is None or self.is_cancelled():
            return
        try:
            result = task()
            if not self.is_cancelled():
                self._result = result
        except (Exception, SystemExit) as error:
            logger.exception("Background task failed")
            self._error = str(error) or type(error).__name__
