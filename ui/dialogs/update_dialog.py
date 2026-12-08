"""
更新相关对话框模块
包含更新日志展示、更新检查、更新进度等对话框
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

from PyQt6.QtCore import Qt, pyqtSignal, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QWidget, QFrame, QScrollArea, QProgressBar, QMessageBox,
    QCheckBox
)

from services.update_service import get_update_service, UpdateInfo, UpdateService
from ui.i18n import tr
from ui.styles import refresh_widget_style, get_ui_constant
from ui.theme_manager import get_color
from yh_mods_manager_sdk.ui_enums import PropertyName, ButtonType
from ui.ui_enums import LabelType, ScrollAreaType, FrameType
from utils.icons import get_icon
from workers.background_task_worker import BackgroundTaskWorker

class ChangelogDialog(QDialog):
    def __init__(self, parent=None, *, limit: int = 5):
        super().__init__(parent)
        self._limit = limit
        self._update_service = get_update_service()
        self._setup_ui()

    def _setup_ui(self):
        self.setWindowTitle(tr("about_changelog"))
        self.setMinimumSize(get_ui_constant('update_dialog', 'main_min_width', 500),
                            get_ui_constant('update_dialog', 'main_min_height', 450))
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        title_label = QLabel(tr("about_changelog"))
        title_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.DIALOG_TITLE.value)
        refresh_widget_style(title_label)
        layout.addWidget(title_label)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setProperty(PropertyName.SCROLL_AREA_TYPE.value, ScrollAreaType.CHANGELOG.value)

        content_widget = QWidget()
        content_layout = QVBoxLayout(content_widget)
        content_layout.setSpacing(16)

        # Startup and manual update checks populate the shared online cache.
        entries = self._update_service.get_changelog_entries(self._limit, refresh=False)
        if not entries:
            release_btn = QPushButton(tr("update_release_page"))
            release_url = self._update_service.get_release_url()
            release_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(release_url)))
            content_layout.addWidget(release_btn)

        for i, entry in enumerate(entries):
            entry_widget = self._create_changelog_entry(entry)
            content_layout.addWidget(entry_widget)

            if i < len(entries) - 1:
                line = QFrame()
                line.setFrameShape(QFrame.Shape.HLine)
                line.setProperty(PropertyName.FRAME_TYPE.value, FrameType.SEPARATOR.value)
                refresh_widget_style(line)
                content_layout.addWidget(line)

        content_layout.addStretch()
        scroll.setWidget(content_widget)
        layout.addWidget(scroll)

        close_btn = QPushButton(tr("close"))
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn)

    @staticmethod
    def _create_changelog_entry(entry) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        header_layout = QHBoxLayout()

        version_label = QLabel(f"v{entry.version}")
        version_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.CHANGELOG_VERSION.value)
        refresh_widget_style(version_label)
        header_layout.addWidget(version_label)

        date_label = QLabel(entry.date)
        date_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.CHANGELOG_DATE.value)
        refresh_widget_style(date_label)
        header_layout.addWidget(date_label)

        header_layout.addStretch()
        layout.addLayout(header_layout)

        for change in entry.changes:
            change_label = QLabel(f"• {change}")
            change_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.CHANGELOG_ITEM.value)
            change_label.setWordWrap(True)
            refresh_widget_style(change_label)
            layout.addWidget(change_label)

        return widget


class _UpdateDownloadWorker(BackgroundTaskWorker):
    progress = pyqtSignal(int, int)

    def __init__(self, service: UpdateService, update_info: UpdateInfo, parent=None):
        super().__init__(
            lambda: service.download_update(
                update_info, self.progress.emit, cancelled=self.is_cancelled, raise_on_error=True,
            ),
            parent,
        )


class UpdateCheckDialog(QDialog):
    def __init__(self, parent=None, *, update_info: UpdateInfo | None = None):
        super().__init__(parent)
        self._update_service = get_update_service()
        self._update_info: Optional[UpdateInfo] = None
        self._download_path: Optional[str] = None
        self._worker: BackgroundTaskWorker | None = None
        self._update_timer = QTimer(self)
        self._update_timer.timeout.connect(self._check_update_complete)
        self._update_checks_remaining = 0
        self._updating: bool = False
        self._pending_result: int | None = None
        self._setup_ui()
        if update_info is None:
            self._start_check()
        else:
            self._on_check_finished(True, update_info)

    def _setup_ui(self):
        self.setWindowTitle(tr("about_check_update"))
        self.setMinimumSize(get_ui_constant('update_dialog', 'download_min_width', 400),
                            get_ui_constant('update_dialog', 'download_min_height', 300))
        self.setModal(True)

        self._layout = QVBoxLayout(self)
        self._layout.setSpacing(16)

        self._status_label = QLabel(tr("update_checking"))
        self._status_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.DIALOG_STATUS.value)
        self._status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status_label.setWordWrap(True)
        refresh_widget_style(self._status_label)
        self._layout.addWidget(self._status_label)

        self._progress_bar = QProgressBar()
        self._progress_bar.setVisible(False)
        self._layout.addWidget(self._progress_bar)

        self._info_widget = QWidget()
        self._info_layout = QVBoxLayout(self._info_widget)
        self._info_layout.setSpacing(8)
        self._info_widget.setVisible(False)
        self._layout.addWidget(self._info_widget)

        self._button_layout = QHBoxLayout()
        self._button_layout.addStretch()

        self._release_url = ""
        self._release_btn = QPushButton(tr("update_release_page"))
        self._release_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self._release_url)))
        self._release_btn.setVisible(False)
        self._button_layout.addWidget(self._release_btn)

        self._action_btn = QPushButton(tr("ok"))
        self._action_btn.clicked.connect(self.accept)
        self._button_layout.addWidget(self._action_btn)

        self._cancel_btn = QPushButton(tr("cancel"))
        self._cancel_btn.clicked.connect(self.reject)
        self._cancel_btn.setVisible(False)
        self._button_layout.addWidget(self._cancel_btn)

        self._layout.addLayout(self._button_layout)

    def _start_check(self):
        self._status_label.setText(tr("update_checking"))
        self._progress_bar.setRange(0, 0)
        self._progress_bar.setVisible(True)
        self._action_btn.setEnabled(False)
        self._cancel_btn.setVisible(True)
        worker = BackgroundTaskWorker(lambda: self._update_service.check_for_updates(force=True, raise_on_error=True), self)
        self._start_task(worker, lambda result: self._on_check_finished(*result), self._on_check_error)

    def _on_check_finished(self, has_update: bool, update_info: Optional[UpdateInfo]):
        self._progress_bar.setVisible(False)
        self._action_btn.setEnabled(True)
        self._cancel_btn.setVisible(False)
        if has_update and update_info:
            self._update_info = update_info
            self._show_update_available(update_info)
        else:
            self._status_label.setText(tr("update_no_update"))

    def _on_check_error(self, error: str):
        self._progress_bar.setVisible(False)
        self._action_btn.setEnabled(True)
        self._cancel_btn.setVisible(False)
        self._show_release_page(self._update_service.get_release_url())
        self._status_label.setText(f"{tr('update_check_failed')}: {error}")

    def _show_release_page(self, url: str):
        self._release_url = url
        self._release_btn.setVisible(bool(url))

    def _show_update_available(self, update_info: UpdateInfo):
        status = "update_breaking_available" if update_info.breaking_change else "update_available"
        self._status_label.setText(tr(status).format(version=update_info.version))
        self._show_release_page(update_info.release_url)
        self._info_widget.setVisible(update_info.breaking_change or update_info.can_download)

        if update_info.breaking_change:
            self._info_layout.addWidget(_breaking_update_notice())
        if not update_info.can_download:
            return

        self._status_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.DIALOG_STATUS_SUCCESS.value)
        refresh_widget_style(self._status_label)

        for i in reversed(range(self._info_layout.count())):
            self._info_layout.itemAt(i).widget().deleteLater()

        version_label = QLabel(f"{tr('update_new_version')}: v{update_info.version}")
        version_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.UPDATE_INFO.value)
        refresh_widget_style(version_label)
        self._info_layout.addWidget(version_label)

        if update_info.file_size:
            size_mb = update_info.file_size / (1024 * 1024)
            size_label = QLabel(f"{tr('update_file_size')}: {size_mb:.2f} MB")
            size_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.UPDATE_INFO.value)
            refresh_widget_style(size_label)
            self._info_layout.addWidget(size_label)

        self._action_btn.setText(tr("update_download"))
        self._action_btn.clicked.disconnect()
        self._action_btn.clicked.connect(self._start_download)

        self._cancel_btn.setVisible(True)

    def _start_download(self):
        if (self._worker is not None or self._updating or not self._update_info
                or not self._update_info.can_download):
            return

        self._status_label.setText(tr("update_downloading"))
        self._progress_bar.setVisible(True)
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setValue(0)
        self._action_btn.setEnabled(False)

        worker = _UpdateDownloadWorker(self._update_service, self._update_info, self)
        worker.progress.connect(self._on_download_progress)
        self._start_task(worker, self._on_download_finished, self._on_download_error)

    def _on_download_progress(self, current: int, total: int):
        if self._pending_result is not None:
            return
        if total > 0:
            self._progress_bar.setRange(0, 100)
            percent = int(current * 100 / total)
            self._progress_bar.setValue(percent)
        else:
            self._progress_bar.setRange(0, 0)

    def _on_download_finished(self, download_path: str | None):
        if not download_path:
            self._on_download_error(tr("update_download_failed"))
            return
        self._download_path = download_path
        self._status_label.setText(tr("update_download_complete"))
        self._progress_bar.setVisible(False)
        self._action_btn.setEnabled(True)
        self._action_btn.clicked.disconnect()
        if self._update_info.requires_manual_installation:
            self._action_btn.setText(tr("open_folder"))
            folder_url = QUrl.fromLocalFile(str(Path(download_path).parent))
            self._action_btn.clicked.connect(lambda: QDesktopServices.openUrl(folder_url))
        else:
            self._action_btn.setText(tr("update_install"))
            self._action_btn.clicked.connect(self._install_update)

    def _on_download_error(self, error: str):
        self._status_label.setText(f"{tr('update_download_failed')}: {error}")
        self._progress_bar.setVisible(False)
        self._action_btn.setEnabled(True)
        self._cancel_btn.setEnabled(True)

    def _install_update(self):
        if (self._worker is not None or self._updating or not self._download_path
                or not self._update_info or self._update_info.requires_manual_installation):
            return

        reply = QMessageBox.question(
            self,
            tr("update_install"),
            tr("update_install_confirm"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )

        if reply != QMessageBox.StandardButton.Yes:
            return

        self._updating = True
        self._status_label.setText(tr("update_installing"))
        self._progress_bar.setRange(0, 0)
        self._progress_bar.setVisible(True)
        self._action_btn.setEnabled(False)
        self._cancel_btn.setEnabled(False)
        download_path = self._download_path
        worker = BackgroundTaskWorker(lambda: self._update_service.install_update(download_path), self)
        self._start_task(worker, self._on_install_finished, self._finish_update_with_error)

    def _on_install_finished(self, result: tuple[bool, str] | None):
        if result is None:
            self._finish_update_with_error(tr("update_install_failed"))
            return
        success, message = result
        if success:
            self._start_update_complete_watcher()
            if self._update_service.execute_update_restart():
                self._status_label.setText(tr("update_waiting_complete"))
            else:
                self._finish_update_with_error(tr("update_install_failed"))
        else:
            if message == "update_platform_unsupported":
                message = tr(message)
            self._finish_update_with_error(f"{tr('update_install_failed')}: {message}")

    def _start_update_complete_watcher(self):
        self._update_service.consume_update_marker()
        self._update_checks_remaining = 240
        self._update_timer.start(500)

    def _finish_update_with_error(self, message: str):
        self._update_timer.stop()
        self._updating = False
        self._progress_bar.setVisible(False)
        self._action_btn.setEnabled(True)
        self._cancel_btn.setEnabled(True)
        QMessageBox.critical(self, tr("update_install"), message)

    def _check_update_complete(self):
        status = self._update_service.consume_update_marker()
        if status is None:
            self._update_checks_remaining -= 1
            if self._update_checks_remaining <= 0:
                self._finish_update_with_error(tr("update_install_failed"))
            return
        if status != "completed":
            self._finish_update_with_error(tr("update_install_failed"))
            return
        self._update_timer.stop()
        self._progress_bar.setVisible(False)
            
        QMessageBox.information(
            self,
            tr("update_install"),
            tr("update_complete_restart")
        )
        self._updating = False
        self.accept()
        if self.parent():
            from PyQt6.QtWidgets import QWidget
            parent = self.parent()
            while parent.parent():
                parent = parent.parent()
            if isinstance(parent, QWidget):
                parent.close()

    def _start_task(
        self, worker: BackgroundTaskWorker, ready: Callable[[Any], None], failed: Callable[[str], None],
    ):
        self._worker = worker
        worker.finished.connect(lambda: self._complete_task(worker, ready, failed))
        worker.start()

    def _complete_task(
        self, worker: BackgroundTaskWorker, ready: Callable[[Any], None], failed: Callable[[str], None],
    ):
        if self._worker is not worker:
            return
        self._worker = None
        worker.deleteLater()
        if self._pending_result is not None:
            result, self._pending_result = self._pending_result, None
            super().done(result)
            return
        try:
            outcome = worker.result()
        except OSError as error:
            failed(str(error))
        else:
            ready(outcome)

    def closeEvent(self, event):
        if self._updating or self._worker is not None:
            event.ignore()
            self.reject()
            return
        super().closeEvent(event)

    def done(self, result: int):
        if self._updating:
            return
        if self._worker is None:
            super().done(result)
        elif self._pending_result is None:
            self._pending_result = result
            self._worker.cancel()
            self._action_btn.setEnabled(False)
            self._cancel_btn.setEnabled(False)


def _breaking_update_notice() -> QLabel:
    label = QLabel(tr("update_breaking_notice"))
    label.setWordWrap(True)
    return label


class UpdateNotificationDialog(QDialog):
    def __init__(self, update_info: UpdateInfo, parent=None):
        super().__init__(parent)
        self._update_info = update_info
        self._setup_ui()

    def _setup_ui(self):
        self.setWindowTitle(tr("update_available_title"))
        self.setMinimumSize(get_ui_constant('update_dialog', 'changelog_min_width', 400),
                            get_ui_constant('update_dialog', 'changelog_min_height', 300))
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        header_layout = QHBoxLayout()
        icon_label = QLabel()
        icon = get_icon('cloud', get_color('accent'), 32)
        icon_label.setPixmap(icon.pixmap(32, 32))
        header_layout.addWidget(icon_label)

        title_label = QLabel(tr("update_breaking_available").format(version=self._update_info.version)
                             if self._update_info.breaking_change else tr("update_available_title"))
        title_label.setWordWrap(True)
        title_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.DIALOG_TITLE.value)
        refresh_widget_style(title_label)
        header_layout.addWidget(title_label)
        header_layout.addStretch()
        layout.addLayout(header_layout)

        if self._update_info.breaking_change:
            layout.addWidget(_breaking_update_notice())
        else:
            version_label = QLabel(tr("update_new_version_available").format(current=self._update_info.version))
            version_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.UPDATE_INFO.value)
            refresh_widget_style(version_label)
            layout.addWidget(version_label)

            if self._update_info.file_size:
                size_mb = self._update_info.file_size / (1024 * 1024)
                size_label = QLabel(f"{tr('update_file_size')}: {size_mb:.2f} MB")
                size_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.UPDATE_INFO.value)
                refresh_widget_style(size_label)
                layout.addWidget(size_label)

        self._disable_checkbox = QCheckBox(tr("update_disable_check"))
        layout.addWidget(self._disable_checkbox)

        layout.addStretch()

        btn_layout = QHBoxLayout()

        skip_btn = QPushButton(tr("ok" if self._update_info.breaking_change else "update_skip"))
        skip_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.STANDARD.value)
        skip_btn.clicked.connect(self.reject)
        btn_layout.addWidget(skip_btn)

        btn_layout.addStretch()

        if self._update_info.can_download:
            update_btn = QPushButton(tr("update_now"))
            update_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.PRIMARY.value)
            update_btn.clicked.connect(self.accept)
            btn_layout.addWidget(update_btn)
        if self._update_info.release_url:
            release_btn = QPushButton(tr("update_release_page"))
            release_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self._update_info.release_url)))
            btn_layout.addWidget(release_btn)

        layout.addLayout(btn_layout)

    def disable_checks_requested(self) -> bool:
        return self._disable_checkbox.isChecked()
