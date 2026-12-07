from collections.abc import Iterable

from PyQt6.QtWidgets import QMessageBox

from ui.i18n import tr


class UnsavedChangesMixin:
    _saved_enabled_order: tuple[str, ...]

    def _mark_saved(self, enabled_order: Iterable[str] | None = None):
        if enabled_order is None:
            enabled_order = self.mod_service.enabled_mod_order
        self._saved_enabled_order = tuple(enabled_order)

    def _check_unsaved_changes(self) -> bool:
        return (self._profile_options_draft is None
                and self._saved_enabled_order == tuple(self.mod_service.enabled_mod_order))

    def _prompt_unsaved_changes(self, title_key: str, message_key: str, save_btn_key: str = "save") -> bool:
        if self._check_unsaved_changes():
            return True
        preview = self._profile_preview_state()
        msg_box = QMessageBox(self)
        msg_box.setWindowTitle(tr(title_key))
        msg_box.setText(tr(message_key))
        msg_box.setIcon(QMessageBox.Icon.Warning)
        save_btn = msg_box.addButton(tr(save_btn_key), QMessageBox.ButtonRole.AcceptRole)
        discard_btn = msg_box.addButton(tr("discard_changes"), QMessageBox.ButtonRole.DestructiveRole)
        msg_box.exec()
        clicked_btn = msg_box.clickedButton()
        if preview != self._profile_preview_state():
            return False
        if clicked_btn == save_btn:
            return self._save_current_profile()
        elif clicked_btn == discard_btn:
            return True
        return False

    def _prompt_unsaved_changes_for_switch(self) -> bool:
        return self._prompt_unsaved_changes(
            "unsaved_changes_title",
            "unsaved_changes_message",
            "save_and_continue"
        )

    def _prompt_unsaved_changes_for_exit(self) -> bool:
        return self._prompt_unsaved_changes(
            "confirm_exit",
            "confirm_exit_unsaved",
            "save"
        )

    def _prepare_close(self) -> bool:
        if not self._prompt_unsaved_changes_for_exit():
            return False
        if not self.mod_manager.save_metadata():
            QMessageBox.warning(self, tr("error_title"), tr("error_save_profile"))
            return False
        maximized = self.isMaximized()
        self.config_manager.save_window_state(maximized, None if maximized else (self.width(), self.height()))

        if self.game_adapter and not self.config_manager.save_profile_selection():
            self._offer_profile_selection_retry()
        return True
