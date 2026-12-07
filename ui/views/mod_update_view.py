"""
MOD更新管理界面
独立的MOD更新监控界面，展示MOD的更新状态
"""

import logging
import os
from datetime import datetime
from typing import Optional

from PyQt6.QtCore import pyqtSignal, QTimer
from PyQt6.QtGui import QShowEvent
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QStackedWidget, QApplication
)

from core.config_manager import ConfigManager
from core.event_bus import EventType, Event
from core.mod_service import ModService
from services.steam_service import create_steam_service
from ui.i18n import tr
from yh_mods_manager_sdk.ui_enums import PropertyName, ButtonType
from ui.ui_enums import LabelType, WidgetType
from ui.styles import get_calculated_font_size, FontSize, get_ui_constant
from ui.theme_manager import get_theme_manager
from ui.toast_widget import ToastManager
from ui.widgets.mod_update_table import ModUpdateTable, EmptyStateWidget, LoadingOverlay
from utils.file_utils import get_app_data_dir
from utils.mod_ui_utils import ModUIUtils
from workers.mod_update_coordinator import ModUpdateCoordinator, ModUpdateInput

logger = logging.getLogger(__name__)


class ModUpdateView(QWidget):
    """MOD更新管理界面
    
    功能：
    1. 展示MOD更新状态列表
    2. 支持Steam创意工坊更新检测
    3. 响应主界面事件实现增量更新
    4. 支持游戏切换时数据清空
    """

    idle = pyqtSignal()

    def __init__(self, config_manager: ConfigManager, mod_service: ModService,
                 base_font_size: int = 12, parent=None):
        super().__init__(parent)
        self._config_manager = config_manager
        self._mod_service = mod_service
        self._base_font_size = base_font_size
        self._steam_monitor_disabled = config_manager.is_steam_monitor_disabled()

        self._steam_service = create_steam_service(self._get_cache_dir())
        self._load_coordinator = ModUpdateCoordinator(self)
        self._load_coordinator.progress.connect(self._on_worker_progress)
        self._load_coordinator.local_ready.connect(self._on_data_ready)
        self._load_coordinator.steam_ready.connect(self._on_steam_ready)
        self._load_coordinator.error.connect(self._on_worker_error)
        self._load_coordinator.idle.connect(self._on_load_idle)
        self._load_timer = QTimer(self)
        self._load_timer.setSingleShot(True)
        self._load_timer.timeout.connect(self._request_data)
        self._force_steam = False
        self._shutting_down = False
        self._is_data_loaded = False
        self._is_loading = False
        self._current_game_id: Optional[str] = None

        self._pending_states: set[str] = set()
        self._pending_removals: set[str] = set()
        self._pending_names: set[str] = set()
        self._update_timer = QTimer(self)
        self._update_timer.setSingleShot(True)
        self._update_timer.timeout.connect(self._process_pending_updates)

        self._setup_ui()
        self._connect_signals()

    def _setup_ui(self):
        min_width = get_ui_constant('mod_update_view', 'min_width', 800)
        min_height = get_ui_constant('mod_update_view', 'min_height', 500)
        self.setMinimumSize(min_width, min_height)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        self._toolbar = self._create_toolbar()
        layout.addWidget(self._toolbar)

        self._stack = QStackedWidget()

        self._table = ModUpdateTable()
        self._table.open_local_folder_requested.connect(self._on_open_local_folder)
        self._table.open_workshop_requested.connect(self._on_open_workshop)
        self._table.copy_mod_name_requested.connect(self._on_copy_mod_name)
        self._table.copy_mod_id_requested.connect(self._on_copy_mod_id)
        self._stack.addWidget(self._table)

        self._empty_widget = EmptyStateWidget(self._base_font_size)
        self._stack.addWidget(self._empty_widget)

        self._stack.setCurrentWidget(self._empty_widget)
        layout.addWidget(self._stack, 1)

        self._loading_overlay = LoadingOverlay(self._base_font_size, self)
        self._loading_overlay.setGeometry(self.rect())
        self._loading_overlay.hide()

    def _create_toolbar(self) -> QWidget:
        toolbar = QWidget()
        toolbar.setProperty(PropertyName.WIDGET_TYPE.value, WidgetType.UPDATE_TOOLBAR.value)
        layout = QHBoxLayout(toolbar)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        self._refresh_btn = QPushButton(tr("mod_update_refresh"))
        self._refresh_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.STANDARD.value)
        self._refresh_btn.clicked.connect(self._on_refresh_clicked)
        layout.addWidget(self._refresh_btn)

        layout.addStretch()

        self._steam_status_label = QLabel()
        self._update_steam_status_label()
        self._steam_status_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.STEAM_STATUS.value)
        font = self._steam_status_label.font()
        font.setPointSize(get_calculated_font_size(self._base_font_size, FontSize.SMALL))
        self._steam_status_label.setFont(font)
        layout.addWidget(self._steam_status_label)

        return toolbar

    def showEvent(self, event: QShowEvent):
        super().showEvent(event)
        if not self._is_data_loaded:
            self._load_data()
        elif self._pending_names:
            self._table.refresh_names(self._pending_names)
            self._pending_names.clear()

    def _update_steam_status_label(self):
        if self._steam_monitor_disabled:
            self._steam_status_label.setText(tr("mod_update_steam_disabled"))
        else:
            self._steam_status_label.setText(tr("mod_update_steam_enabled"))

    def _connect_signals(self):
        event_bus = self._mod_service.event_bus
        event_bus.subscribe(EventType.MODS_CHANGED, self._on_mods_changed)
        event_bus.subscribe(EventType.GAME_CHANGED, self._on_game_changed)

        theme_manager = get_theme_manager()
        theme_manager.theme_changed.connect(self._on_theme_changed)

    @staticmethod
    def _get_cache_dir() -> str:
        app_dir = get_app_data_dir()
        cache_dir = os.path.join(app_dir, 'cache')
        os.makedirs(cache_dir, exist_ok=True)
        return cache_dir

    def _on_theme_changed(self):
        self._update_steam_status_label()
        self._toolbar.style().unpolish(self._toolbar)
        self._toolbar.style().polish(self._toolbar)

    def set_current_game(self, game_id: str):
        if self._current_game_id != game_id:
            self._current_game_id = game_id
            self._steam_monitor_disabled = self._config_manager.is_steam_monitor_disabled()
            self._reset_data()
            self._update_status(tr("mod_update_status_ready"))

    @property
    def is_idle(self) -> bool:
        return self._load_coordinator.is_idle and not self._load_timer.isActive()

    def _reset_data(self):
        self._load_timer.stop()
        self._load_coordinator.invalidate()
        self._update_timer.stop()
        self._pending_states.clear()
        self._pending_removals.clear()
        self._pending_names.clear()
        self._is_data_loaded = False
        self._is_loading = False
        self._table.clear_data()
        self._stack.setCurrentWidget(self._empty_widget)
        self._update_steam_status_label()
        self._hide_loading()

    def _load_data(self, *, force_steam: bool = False):
        if self._shutting_down or self._is_data_loaded or self._is_loading:
            return

        self._is_loading = True
        self._force_steam = force_steam
        self._show_loading()
        self._update_status(tr("mod_update_loading"))
        self._load_timer.start(10)

    def _request_data(self):
        try:
            mods = tuple(
                ModUpdateInput(mod.id, mod.path, mod.source)
                for mod in self._mod_service.all_mods
            )
            if mods:
                steam = None if self._steam_monitor_disabled else self._steam_service
                self._load_coordinator.request(mods, steam, force_steam=self._force_steam)
            else:
                self._on_data_ready({})
        except Exception as error:
            logger.exception("Could not prepare Mod update data")
            self._on_worker_error(str(error))

    def _on_load_idle(self):
        self._update_steam_status_label()
        if self.is_idle:
            self.idle.emit()

    def _on_worker_progress(self, _done: int, total: int):
        if total:
            self._steam_status_label.setText(tr("mod_update_fetching_steam").format(total))
        else:
            self._update_status(tr("mod_update_collecting_local"))

    def _on_data_ready(self, local_times: dict[str, datetime]):
        self._table.set_data(self._mod_service.all_mods, local_times)
        self._pending_names.clear()
        loaded = self._table.rowCount()
        self._stack.setCurrentWidget(self._table if loaded else self._empty_widget)
        self._is_data_loaded = True
        self._is_loading = False
        self._hide_loading()
        self._update_status(tr("mod_update_status_loaded", loaded) if loaded else tr("mod_update_empty"))

    def _on_steam_ready(self, times: dict[str, datetime]):
        self._table.apply_steam_times(times)

    def _on_worker_error(self, error: str):
        self._is_loading = False
        self._hide_loading()
        self._update_status(tr("mod_update_status_steam_error").format(error))

    def _show_loading(self):
        self._loading_overlay.setGeometry(self.rect())
        self._loading_overlay.show_overlay(tr("mod_update_loading"))

    def _hide_loading(self):
        self._loading_overlay.hide_overlay()

    def _on_refresh_clicked(self):
        self._reset_data()
        self._load_data(force_steam=True)

    def _on_open_local_folder(self, mod_id: str):
        mod = self._mod_service.get_mod_by_id(mod_id)
        ModUIUtils.open_mod_folder(mod)

    def _on_open_workshop(self, mod_id: str):
        ModUIUtils.open_workshop_page(self._mod_service.get_mod_by_id(mod_id))

    def _on_copy_mod_name(self, mod_id: str):
        mod = self._mod_service.get_mod_by_id(mod_id)
        if mod:
            clipboard = QApplication.clipboard()
            clipboard.setText(mod.display_name)
            ToastManager.show(tr("copied_to_clipboard").format(mod.display_name))

    @staticmethod
    def _on_copy_mod_id(mod_id: str):
        clipboard = QApplication.clipboard()
        clipboard.setText(mod_id)
        ToastManager.show(tr("copied_to_clipboard").format(mod_id))

    def refresh_mod_names(self, mod_ids: set[str]):
        if self.isVisible():
            self._table.refresh_names(mod_ids)
        elif self._is_data_loaded:
            self._pending_names.update(mod_ids)

    def _on_mods_changed(self, event: Event):
        change = event.data["change"]
        if change.catalog_refreshed:
            self._reset_data()
            if self.isVisible():
                self._load_data()
            return

        self._pending_states.update(change.enabled, change.disabled)
        self._pending_removals.update(change.removed)
        if (self._pending_states or self._pending_removals) and not self._update_timer.isActive():
            self._update_timer.start(50)

    def _process_pending_updates(self):
        self._table.apply_changes(self._pending_states, self._pending_removals)
        self._pending_states.clear()
        self._pending_removals.clear()
        if not self._is_loading and not self._table.rowCount():
            self._stack.setCurrentWidget(self._empty_widget)

    def _on_game_changed(self, event: Event):
        game_id = event.data.get("game_id")
        if game_id:
            self.set_current_game(game_id)
            if self.isVisible():
                self._load_data()

    def _update_status(self, message: str):
        self._loading_overlay.set_status(message)

    def on_steam_monitor_setting_changed(self, disabled: bool):
        if self._steam_monitor_disabled == disabled:
            return
        self._steam_monitor_disabled = disabled
        self._reset_data()
        if self.isVisible():
            self._load_data()

    def cleanup(self):
        if self._shutting_down:
            return
        self._shutting_down = True
        event_bus = self._mod_service.event_bus
        event_bus.unsubscribe(EventType.MODS_CHANGED, self._on_mods_changed)
        event_bus.unsubscribe(EventType.GAME_CHANGED, self._on_game_changed)
        self._load_timer.stop()
        self._load_coordinator.shutdown()
        self._update_timer.stop()
