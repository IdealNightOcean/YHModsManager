from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog, QProgressBar, QVBoxLayout

from workers.background_task_worker import BackgroundTaskWorker


class _TaskDialog(QDialog):
    def reject(self):
        # The operation must finish before its caller can use the result.
        pass


def run_background_task(parent, title, task):
    dialog = _TaskDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
    dialog.setWindowModality(Qt.WindowModality.WindowModal)
    progress = QProgressBar(dialog)
    progress.setRange(0, 0)
    layout = QVBoxLayout(dialog)
    layout.addWidget(progress)
    dialog.setMinimumWidth(280)

    worker = BackgroundTaskWorker(task, dialog)
    worker.finished.connect(dialog.accept)
    worker.start()
    try:
        dialog.exec()
    finally:
        worker.wait()
        dialog.deleteLater()
    return worker.result()
