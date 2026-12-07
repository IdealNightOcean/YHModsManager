from collections.abc import Callable

from PyQt6.QtCore import QTimer

from ui.styles import get_ui_constant


class Debouncer:
    def __init__(self, callback: Callable[[], None], *, config_key: str):
        self._timer = QTimer()
        self._timer.setInterval(get_ui_constant("debounce", config_key, 100))
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(callback)

    def trigger(self):
        self._timer.start()

    def cancel(self):
        self._timer.stop()
