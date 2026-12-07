import logging
import os
from dataclasses import replace

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QFileDialog, QMessageBox, QProgressDialog

from yh_mods_manager_sdk import ModProfile
from ui.i18n import tr
from ui.toast_widget import ToastManager
from workers.background_task_worker import BackgroundTaskWorker

logger = logging.getLogger(__name__)


class SaveImportMixin:
    def _update_save_import_action(self):
        has_parser = bool(self.game_adapter and self.game_adapter.get_save_parser_capabilities())
        self.import_from_save_action.setEnabled(has_parser)

        if has_parser:
            self.import_from_save_action.setToolTip("")
        else:
            self.import_from_save_action.setToolTip(tr("no_save_parser_tooltip"))

    def _import_from_save(self):
        if self._close_prepared or self._pending_game_switch or self._save_import_wait is not None:
            return
        if (not self._scan_coordinator.is_idle or self._scan_ui_state is not None
                or self._scan_render_state is not None):
            QMessageBox.information(self, tr("info"), tr("scan_mods_loading"))
            return
        if not self.game_adapter or not self.game_adapter.get_save_parser_capabilities():
            QMessageBox.warning(self, tr("error_title"), tr("no_save_parser_tooltip"))
            return

        save_filter = self.game_adapter.get_save_file_filter()
        default_save_dir_path = self.config_manager.get_default_save_dir_path() if self.config_manager else ""
        token = self._game_session.token
        save_path, _ = QFileDialog.getOpenFileName(
            self,
            tr("select_save_file"),
            default_save_dir_path,
            save_filter
        )

        if not save_path or token != self._game_session.token:
            return

        adapter = self.game_adapter
        self._save_import_wait = QProgressDialog(tr("import_from_save"), "", 0, 0, self)
        self._save_import_wait.setCancelButton(None)
        self._save_import_wait.setWindowModality(Qt.WindowModality.WindowModal)
        self._save_import_wait.setAutoClose(False)
        self._save_import_wait.setMinimumDuration(0)
        self._save_import_wait.show()
        wait = self._save_import_wait
        preparation = self._game_session.prepare_save_import()
        QTimer.singleShot(0, lambda: self._advance_save_import(wait, preparation, adapter, save_path, token))

    def _advance_save_import(self, wait, preparation, adapter, save_path, token):
        if self._save_import_wait is not wait:
            return
        if self._close_prepared or self._pending_game_switch or token != self._game_session.token:
            self._close_save_import_wait()
            return
        try:
            next(preparation)
        except StopIteration as completed:
            self._start_save_import_worker(completed.value, adapter, save_path, token)
        except Exception as error:
            logger.exception("Failed to prepare save import")
            self._close_save_import_wait()
            QMessageBox.warning(self, tr("error_title"), str(error))
        else:
            QTimer.singleShot(0, lambda: self._advance_save_import(wait, preparation, adapter, save_path, token))

    def _start_save_import_worker(self, context, adapter, save_path, token):
        def load_save_profile():
            parse_result = adapter.parse_save_file(save_path, context)
            profile = None
            if parse_result.success and parse_result.mod_order:
                profile = adapter.create_save_import_profile(parse_result, context)
            return parse_result, profile

        worker = BackgroundTaskWorker(load_save_profile, self)
        self._save_import_worker = worker
        worker.finished.connect(
            lambda current=worker, request_token=token, path=save_path:
            self._on_save_import_finished(current, request_token, path)
        )
        worker.start()

    def _close_save_import_wait(self):
        wait, self._save_import_wait = self._save_import_wait, None
        if wait is not None:
            wait.close()
            wait.deleteLater()

    def _cancel_save_import(self):
        if self._save_import_worker is not None:
            self._save_import_worker.cancel()
        else:
            self._close_save_import_wait()

    def _on_save_import_finished(self, worker, token, save_path: str):
        if worker is not self._save_import_worker:
            return
        self._save_import_worker = None
        worker.deleteLater()
        self._close_save_import_wait()
        if self._close_prepared:
            self._finish_pending_close()
            return
        if self._pending_game_switch:
            self._finish_pending_game_switch()
            return
        if token != self._game_session.token:
            return
        try:
            result = worker.result()
        except OSError as error:
            QMessageBox.warning(self, tr("error_title"), str(error))
            return
        if result is None:
            return
        parse_result, temp_profile = result

        if not parse_result.success:
            QMessageBox.warning(self, tr("error_title"), parse_result.error_message or tr("save_parse_failed"))
            return

        if not parse_result.mod_order:
            QMessageBox.information(self, tr("info"), tr("save_no_mods"))
            return

        if temp_profile is None:
            QMessageBox.warning(self, tr("error_title"), tr("save_parse_failed"))
            return

        try:
            self._show_save_import_dialog(temp_profile, save_path, token)
        except (Exception, SystemExit) as error:
            logger.exception("Failed to import save profile")
            QMessageBox.warning(self, tr("error_title"), str(error))

    def _show_save_import_dialog(self, temp_profile: ModProfile, save_path: str, token):
        base_name = os.path.splitext(os.path.basename(save_path))[0]
        current_name, current_profile = self.current_profile_name, self.current_profile

        msg_box = QMessageBox(self)
        msg_box.setWindowTitle(tr("import_from_save"))
        msg_box.setIcon(QMessageBox.Icon.Question)

        mod_count = len(temp_profile.mod_order)
        msg_box.setText(tr("save_import_options").format(mod_count, base_name))

        btn_create_new = msg_box.addButton(tr("create_new_profile"), QMessageBox.ButtonRole.ActionRole)
        btn_overwrite = msg_box.addButton(tr("overwrite_current"), QMessageBox.ButtonRole.ActionRole)
        btn_overwrite.setEnabled(current_profile is not None)

        try:
            msg_box.exec()
            clicked = msg_box.clickedButton()
        finally:
            msg_box.deleteLater()

        if token != self._game_session.token:
            return
        if clicked == btn_create_new:
            self._commit_save_import(temp_profile, base_name, token, overwrite=False)
        elif (clicked == btn_overwrite and current_name == self.current_profile_name
                and current_profile is self.current_profile):
            self._commit_save_import(temp_profile, base_name, token, overwrite=True)

    def _commit_save_import(self, profile: ModProfile, base_name: str, token, *, overwrite: bool):
        if token != self._game_session.token:
            return
        scope = self._profile_import_scope()
        current = self.current_profile if overwrite else None
        if overwrite and current is None:
            ToastManager.show(tr("no_profile_selected"))
            return

        current_version = self.mod_service.manager.game_version
        adapter = self.game_adapter
        plan = self.config_manager.prepare_profile_candidate(
            profile, base_name, current_version, installed_mods=self.mod_service.all_mods,
            case_sensitive=adapter is not None and adapter.is_case_sensitive_id(),
        )
        if not self._allow_game_import(plan):
            return
        name = self.current_profile_name if overwrite else plan.available_name
        profile = self._review_profile_import(plan, name, scope)
        if profile is None:
            return
        if not overwrite and not self._prompt_unsaved_changes_for_switch():
            return
        if (scope != self._profile_import_scope()
                or (overwrite and (name != self.current_profile_name or current is not self.current_profile))):
            return

        # Native saves can list missing names without a structured reference.
        order = [mod_id for mod_id in dict.fromkeys(profile.mod_order)
                 if mod_id in profile.mod_references or self.mod_service.get_mod_by_id(mod_id) is not None]
        candidate = replace(current or profile, game_id=profile.game_id or token.game_id,
                            game_version=profile.game_version, mod_order=order,
                            mod_references=profile.mod_references)
        self._apply_profile_import(name, candidate, overwrite=overwrite, current_version=current_version,
                                   status_key="save_import_applied" if overwrite else "save_import_created")
