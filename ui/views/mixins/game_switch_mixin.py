import logging

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QMessageBox

from plugin_system.plugin_loader import get_plugin_loader
from yh_mods_manager_sdk import GameAdapter, GamePaths
from ui.draggable_list import DraggableListWidget
from ui.i18n import tr
from ui.plugin_compatibility import warn_plugin_compatibility
from yh_mods_manager_sdk.ui_enums import EventSource
from ui.toast_widget import ToastManager

logger = logging.getLogger(__name__)


class GameSwitchMixin:
    def _game_display_name(self, adapter: GameAdapter) -> str:
        game_info = adapter.get_game_info()
        return self.config_manager.get_game_display_name(
            adapter.game_id, (game_info.default_name if game_info else "") or adapter.game_id,
        )

    def _switch_game(self, plugin_id: str):
        if self._close_prepared or self._pending_game_switch:
            return

        loader = get_plugin_loader()
        target_adapter = loader.get_adapter(plugin_id)
        if target_adapter is None:
            ToastManager.show(tr("game_switch_failed"))
            return
        current_adapter = self.game_adapter
        if target_adapter is current_adapter:
            return
        token = self._game_session.token
        if not self._prompt_unsaved_changes_for_switch() or token != self._game_session.token:
            return

        current_game_name = self._game_display_name(current_adapter) if current_adapter is not None else ""
        target_game_name = self._game_display_name(target_adapter)
        reply = QMessageBox.question(
            self,
            tr("switch_game"),
            tr("confirm_switch_game").format(current_game_name, target_game_name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )

        if (reply != QMessageBox.StandardButton.Yes or token != self._game_session.token
                or self._close_prepared or self._pending_game_switch):
            return

        if current_adapter is not None:
            if not self.mod_manager.save_metadata():
                QMessageBox.warning(self, tr("error_title"), tr("error_save_profile"))
                return
            if not self.config_manager.save_profile_selection():
                self._offer_profile_selection_retry()
                if token != self._game_session.token or self._close_prepared or self._pending_game_switch:
                    return

        self._pending_game_switch = plugin_id
        self._game_session.invalidate()
        self._cancel_scan_ui_processing()
        self._scan_coordinator.invalidate()
        self._invalidate_plugin_analysis()
        self._cancel_save_import()
        self._finish_pending_game_switch()

    def _apply_game_switch(self, plugin_id: str):
        try:
            activated = self._game_session.activate(plugin_id)
        except (Exception, SystemExit):
            logger.exception("Failed to activate game plugin %s", plugin_id)
            activated = False
        if not activated:
            ToastManager.show(tr("game_switch_failed"))
            return

        game_id = self._game_session.token.game_id
        DraggableListWidget.set_game_mime_type(game_id)
        self._clear_mod_lists()
        self._refresh_game_menu()
        self._refresh_plugin_menu()
        self._refresh_game_pages()
        self._refresh_profile_combo()
        self._update_window_title()
        self._update_game_info_label()
        self._update_save_import_action()
        self._update_status()

        self.mod_service.event_bus.emit_game_changed(game_id, source=EventSource.MAIN_WINDOW.value)
        self._load_game_settings()

        ToastManager.show(tr("game_switched").format(self._game_display_name(self.game_adapter)))

    def _load_game_settings(self):
        paths = self.config_manager.get_game_dir_paths_with_detection()
        self._check_game_plugin_compatibility(paths)

        if paths.game_dir_path:
            self._scan_mods()
        else:
            token = self._game_session.token
            QTimer.singleShot(0, lambda: self._select_game_dir_path() if token == self._game_session.token else None)

    def _check_game_plugin_compatibility(self, paths: GamePaths):
        loader = get_plugin_loader()
        info = loader.get_current_plugin_info()
        if info is None:
            return

        version = ""
        if paths.game_dir_path and info.config.supported_game_versions:
            try:
                version = self.game_adapter.detect_game_version(paths)
            except (Exception, SystemExit):
                logger.exception("Failed to detect the game version for %s", info.plugin_id)
        loader.set_detected_game_version(info.plugin_id, version)
        warn_plugin_compatibility(self, loader, info)

    def _update_window_title(self):
        game_name = self._game_display_name(self.game_adapter) if self.game_adapter is not None else ""
        if game_name:
            self.setWindowTitle(f"{game_name} - {tr('app_name')}")
        else:
            self.setWindowTitle(tr("app_name"))
