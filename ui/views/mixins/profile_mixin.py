import logging
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Optional

from PyQt6.QtWidgets import QFileDialog, QMessageBox, QInputDialog

from core.dependency_resolver import DependencyResolver
from core.game_session import SessionToken
from core.manager_backup import ManagerBackup
from core.profile_import import ProfileImport
from plugin_system.plugin_loader import get_plugin_loader
from ui.dialogs.background_task_dialog import run_background_task
from ui.dialogs.manager_backup_dialog import export_manager_backup
from ui.dialogs.profile_change_dialog import show_profile_changes
from ui.widgets.missing_mods_dialog import MissingModsDialog
from yh_mods_manager_sdk import ModProfile, ProfileExport, ProfileImporter
from ui.i18n import tr

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ProfilePreviewState:
    session_token: SessionToken
    profile_name: str
    saved_profile: ModProfile | None
    draft_options: dict | None
    resolver: DependencyResolver | None
    enabled_order: list[str]


class ProfileMixin:
    current_profile: Optional[ModProfile]
    current_profile_name: str
    _profile_options_draft: dict | None

    def _export_manager_backup(self):
        if not self._prompt_unsaved_changes_for_switch():
            return
        if not self.mod_manager.save_metadata():
            QMessageBox.warning(self, tr("manager_backup_export"), tr("error_save_profile"))
            return
        config = self.config_manager
        export_manager_backup(self, ManagerBackup(config.config_dir, config.game_data_dir), get_plugin_loader())

    def _saved_profile_options(self) -> dict:
        if self.current_profile and self.current_profile.game_options:
            return self.current_profile.game_options
        if self.game_adapter:
            return self.game_adapter.get_default_profile_options(self.config_manager.get_game_paths())
        return {}

    def _get_profile_options(self) -> tuple[dict, bool]:
        if self._profile_options_draft is not None:
            return deepcopy(self._profile_options_draft), True
        return deepcopy(self._saved_profile_options()), False

    def _set_profile_options(self, options: dict | None):
        if options is not None and options == self._saved_profile_options():
            options = None
        self._profile_options_draft = deepcopy(options)
        self.profile_options_changed.emit()

    def _profile_options_for_save(self) -> dict | None:
        try:
            options, _ = self._get_profile_options()
            return options
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, tr("error_title"), f"{tr('error_save_profile')}\n{error}")
            return None

    def _snapshot_current_profile(self) -> ModProfile | None:
        options = self._profile_options_for_save()
        if options is None:
            return None
        profile = self.current_profile or ModProfile(game_id=self.config_manager.get_game_id())
        return self.mod_manager.snapshot_profile(replace(profile, game_options=options))

    def _compare_saved_profile(self):
        profiles = self.config_manager.get_all_profiles()
        if not profiles:
            QMessageBox.information(self, tr("profile_compare"), tr("no_profile_selected"))
            return
        names = list(profiles)
        current_index = names.index(self.current_profile_name) if self.current_profile_name in profiles else 0
        name, accepted = QInputDialog.getItem(self, tr("profile_compare"), tr("profile_compare_select"),
                                              names, current_index, False)
        if accepted and (current := self._snapshot_current_profile()) is not None:
            show_profile_changes(
                self, tr("profile_compare"), profiles[name], current,
                before_label=tr("profile_diff_saved", name), after_label=tr("profile_diff_current"),
            )

    def _restore_profile_checkpoint(self):
        preview = self._profile_preview_state()
        title = tr("profile_history")
        try:
            checkpoints = run_background_task(self, title, self.config_manager.get_profile_checkpoints)
        except OSError as error:
            QMessageBox.warning(self, title, str(error))
            return
        if preview != self._profile_preview_state():
            return
        if not checkpoints:
            QMessageBox.information(self, title, tr("profile_history_empty"))
            return
        labels = [f"{index}. {entry.created_at.replace('T', ' ')} · {entry.name} · {tr('profile_history_' + entry.reason)}"
                  for index, entry in enumerate(checkpoints, 1)]
        label, accepted = QInputDialog.getItem(self, title, tr("profile_history_select"), labels, 0, False)
        if not accepted or preview != self._profile_preview_state():
            return
        entry = checkpoints[labels.index(label)]
        try:
            restored = run_background_task(self, title, lambda: entry.profile)
        except OSError as error:
            QMessageBox.warning(self, title, str(error))
            return
        if preview != self._profile_preview_state():
            return
        current = self._snapshot_current_profile()
        if current is None:
            return
        name = preview.profile_name or entry.name
        details = [tr("profile_history_target", name)]
        for mod_id in restored.mod_order:
            reference = restored.mod_references[mod_id]
            mod = self.mod_service.get_mod_by_id(mod_id)
            if mod is None:
                details.append(tr("profile_history_missing", reference.get("name") or mod_id))
            elif (version := reference.get("version")) and mod.version and mod.version != version:
                details.append(tr("profile_history_version", mod.display_name, version, mod.version))
        if not show_profile_changes(self, title, current, restored,
                                    details=details, action=tr("profile_history_restore"),
                                    before_label=tr("profile_diff_current"),
                                    after_label=tr("profile_diff_checkpoint", entry.name)):
            return
        if preview != self._profile_preview_state():
            return
        if not self._check_unsaved_changes() and not self.config_manager.record_profile_checkpoint(name, "before_restore", current):
            QMessageBox.warning(self, tr("error_title"), tr("profile_history_save_failed"))
            return
        if not self.config_manager.save_profile(name, restored, overwrite=bool(self.config_manager.get_profile(name))):
            QMessageBox.warning(self, tr("error_title"), tr("error_save_profile"))
            return
        self._refresh_profiles(name)
        self._on_profile_changed(name, skip_unsaved_check=True)

    def _profile_preview_state(self) -> ProfilePreviewState:
        return ProfilePreviewState(
            session_token=self._game_session.token,
            profile_name=self.current_profile_name,
            saved_profile=self.current_profile,
            draft_options=self._profile_options_draft,
            resolver=self.mod_service.resolver,
            enabled_order=self.mod_service.enabled_mod_order,
        )

    def _create_new_profile(self):
        token = self._game_session.token
        if not self._prompt_unsaved_changes_for_switch() or token != self._game_session.token:
            return
        preview = self._profile_preview_state()
        name, ok = QInputDialog.getText(self, tr("new_profile"), tr("profile_name"))
        if ok and name and preview == self._profile_preview_state():
            if self.config_manager.get_profile(name):
                QMessageBox.warning(self, tr("error_title"), tr("profile_exists"))
                return
            options = self._profile_options_for_save()
            if options is None:
                return
            profile = self.mod_manager.create_profile(name, game_options=options)
            if profile:
                self._refresh_profiles(name)
                self._on_profile_changed(name, skip_unsaved_check=True)
                self._notify_profile_saved()
            else:
                QMessageBox.warning(self, tr("error_title"), tr("error_save_profile"))

    def _save_current_profile(self, *, notify_plugins: bool = True):
        options = self._profile_options_for_save()
        if options is None:
            return False
        name, profile = self.current_profile_name, self.current_profile
        if profile is None:
            preview = self._profile_preview_state()
            name, ok = QInputDialog.getText(self, tr("save_profile"), tr("profile_name"))
            if not ok or not name or preview != self._profile_preview_state():
                return False
            profile = self.config_manager.get_profile(name)
            if profile:
                reply = QMessageBox.question(self, tr("overwrite"), tr("overwrite_profile").format(name),
                                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                if reply != QMessageBox.StandardButton.Yes or preview != self._profile_preview_state():
                    return False

        if profile is None:
            profile = self.mod_manager.create_profile(name, game_options=options)
        else:
            profile = replace(profile, game_options=options)
            profile = self.mod_manager.save_to_profile(name, profile)
        if profile is None:
            QMessageBox.warning(self, tr("error_title"), tr("error_save_profile"))
            return False
        self.current_profile = profile
        self.current_profile_name = name
        selection_saved = self.config_manager.set_last_profile(name)
        self._mark_saved()
        self._set_profile_options(None)
        self._refresh_profiles(name)
        self.status_bar.showMessage(tr("profile_saved"))
        if notify_plugins:
            self._notify_profile_saved()
        if not selection_saved:
            self._offer_profile_selection_retry()
        return True

    def _offer_profile_selection_retry(self):
        config = self.config_manager
        token = self._game_session.token
        name = config.get_last_profile_name()
        while config.profile_selection_pending:
            reply = QMessageBox.warning(
                self, tr("error_title"), tr("profile_selection_save_failed"),
                QMessageBox.StandardButton.Retry | QMessageBox.StandardButton.Ignore,
                QMessageBox.StandardButton.Retry,
            )
            if (reply != QMessageBox.StandardButton.Retry or token != self._game_session.token
                    or name != config.get_last_profile_name()):
                return
            if config.save_profile_selection():
                return

    def _notify_profile_saved(self):
        if not self.game_adapter or not self.current_profile:
            return
        try:
            message = self.game_adapter.on_profile_saved(
                self._manager_collection, self.current_profile_name, self.current_profile,
            )
        except Exception as error:
            logger.exception("Game plugin failed to handle profile save")
            message = tr("plugin.operation_failed").format(e=error)
        if message:
            QMessageBox.information(self, tr("game_plugins"), message)

    def _delete_current_profile(self):
        if not self.current_profile:
            return
        preview = self._profile_preview_state()
        message = tr("confirm_delete_profile").format(preview.profile_name)
        if not self._check_unsaved_changes():
            message = tr("unsaved_changes_message") + "\n\n" + message
        reply = QMessageBox.question(self, tr("delete_profile"), message,
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes or preview != self._profile_preview_state():
            return
        success, next_profile_name = self.config_manager.delete_profile(preview.profile_name)
        if not success:
            QMessageBox.warning(self, tr("error_title"), tr("profile_delete_failed"))
            return
        self.current_profile = None
        self.current_profile_name = ""
        if next_profile_name:
            self._refresh_profiles(next_profile_name)
            self._on_profile_changed(next_profile_name, skip_unsaved_check=True)
        else:
            self._set_profile_options(None)
            self._refresh_profiles()
            self._update_status()
            if not self.config_manager.set_last_profile(""):
                self._offer_profile_selection_retry()

    def _rename_current_profile(self):
        if not self.current_profile:
            return
        preview = self._profile_preview_state()
        old_name = preview.profile_name
        new_name, ok = QInputDialog.getText(self, tr("rename"), tr("profile_name"), text=old_name)
        if ok and new_name and new_name != old_name and preview == self._profile_preview_state():
            if self.config_manager.get_profile(new_name):
                QMessageBox.warning(self, tr("error_title"), tr("profile_exists"))
                return
            if self.config_manager.rename_profile(old_name, new_name):
                self.current_profile = self.config_manager.get_profile(new_name)
                self.current_profile_name = new_name
                selection_saved = self.config_manager.set_last_profile(new_name)
                self._refresh_profiles(new_name)
                self.status_bar.showMessage(tr("profile_renamed").format(old_name, new_name))
                if not selection_saved:
                    self._offer_profile_selection_retry()
            else:
                QMessageBox.warning(self, tr("error_title"), tr("error_save_profile"))

    def _on_profile_changed(self, profile_name: str, skip_unsaved_check: bool = False):
        token = self._game_session.token
        if not skip_unsaved_check:
            proceed = self._prompt_unsaved_changes_for_switch()
            if token != self._game_session.token:
                return
            if not proceed:
                self.profile_bar.set_current_profile(self.current_profile_name)
                return
        profile = self.config_manager.get_profile(profile_name)
        if not profile:
            return

        selection_saved = False

        def select_profile():
            nonlocal selection_saved
            self.current_profile = profile
            self.current_profile_name = profile_name
            selection_saved = self.config_manager.set_last_profile(profile_name)

        result = self.mod_service.load_profile(profile, select_profile=select_profile)
        if not result.success or token != self._game_session.token or self.current_profile is not profile:
            return

        self._mark_saved(result.change.enabled_order if result.change is not None else None)
        self._set_profile_options(None)

        self._refresh_mod_lists(True, True, clear_selection=True)
        if not selection_saved:
            self._offer_profile_selection_retry()

    def _export_profile(self, alternate: ProfileExport | None = None):
        if not self.current_profile:
            QMessageBox.warning(self, tr("error_title"), tr("no_profile_selected"))
            return
        preview = self._profile_preview_state()
        default_filename = f"{preview.profile_name}.json"
        title = alternate.title if alternate else tr("export_profile")
        file_path, _ = QFileDialog.getSaveFileName(self, title, default_filename, "JSON Files (*.json)")
        if not file_path or preview != self._profile_preview_state():
            return
        if not self.config_manager.can_export_data_to(file_path):
            QMessageBox.warning(self, title, tr("export_failed"))
            return
        if not self._save_current_profile(notify_plugins=False):
            return
        if alternate is None:
            if not self.mod_manager.export_profile(self.current_profile_name, file_path):
                QMessageBox.warning(self, tr("error_title"), tr("error_save_profile"))
                return
        else:
            try:
                message = alternate.write(self.current_profile_name, self.current_profile, file_path)
            except (Exception, SystemExit) as error:
                logger.exception("Plugin profile export failed")
                QMessageBox.warning(self, title, str(error))
                return
            if message:
                QMessageBox.information(self, title, message)
        self.status_bar.showMessage(tr("profile_exported"))

    def _import_profile(self, alternate: ProfileImporter | None = None):
        title = alternate.title if alternate else tr("import_profile")
        scope = self._profile_import_scope()
        file_path, _ = QFileDialog.getOpenFileName(self, title, "", "JSON Files (*.json)")
        if not file_path or scope != self._profile_import_scope():
            return
        try:
            current_version = self.mod_manager.game_version
            plan = self._prepare_file_import(file_path, current_version, alternate)
            if scope != self._profile_import_scope() or not self._allow_game_import(plan):
                return
            destination = self._choose_file_import_destination(plan, current_version)
            if destination is None or scope != self._profile_import_scope():
                return
            if not self._prompt_unsaved_changes_for_switch() or scope != self._profile_import_scope():
                return

            name, overwrite = destination
            target = self.config_manager.get_profile(name) if overwrite else None
            profile = self._review_profile_import(plan, name, scope)
            if profile is None:
                return
            if overwrite and (target is None or target is not self.config_manager.get_profile(name)):
                QMessageBox.warning(self, tr("error_title"), tr("error_save_profile"))
                return
            if alternate is not None and target is not None and not profile.game_options:
                profile = replace(profile, game_options=deepcopy(target.game_options))
            self._apply_profile_import(name, profile, overwrite=overwrite, current_version=current_version,
                                       status_key="profile_imported")
        except (Exception, SystemExit) as error:
            logger.exception("Failed to import profile")
            QMessageBox.warning(self, tr("error_title"), str(error))

    def _prepare_file_import(self, file_path: str, current_version: str,
                             alternate: ProfileImporter | None) -> ProfileImport:
        mods = self.mod_service.all_mods
        adapter = self.game_adapter
        case_sensitive = adapter is not None and adapter.is_case_sensitive_id()
        if alternate is not None:
            name, profile = alternate.read(file_path)
            return self.config_manager.prepare_profile_candidate(
                profile, name, current_version, installed_mods=mods, case_sensitive=case_sensitive,
            )
        return self.config_manager.prepare_profile_import(
            file_path, current_version, installed_mods=mods, case_sensitive=case_sensitive,
        )

    def _choose_file_import_destination(self, plan: ProfileImport, current_version: str) -> tuple[str, bool] | None:
        name_conflict = plan.name != plan.available_name
        warnings = []
        if plan.version_mismatch:
            warnings.append(tr("import_version_mismatch").format(plan.profile.game_version, current_version))
        if name_conflict:
            warnings.append(tr("profile_name_conflict").format(plan.name))
        if not warnings:
            return plan.available_name, False

        msg_box = QMessageBox(self)
        msg_box.setWindowTitle(tr("import_check_title"))
        msg_box.setIcon(QMessageBox.Icon.Warning)
        msg_box.setText(tr("import_warnings") + ":\n• " + "\n• ".join(warnings))
        msg_box.setStandardButtons(QMessageBox.StandardButton.Cancel)
        proceed = msg_box.addButton(tr("auto_rename" if name_conflict else "continue_import"),
                                    QMessageBox.ButtonRole.ActionRole)
        overwrite_button = None
        if plan.can_overwrite:
            overwrite_button = msg_box.addButton(tr("overwrite"), QMessageBox.ButtonRole.ActionRole)
        try:
            msg_box.exec()
            clicked = msg_box.clickedButton()
            if overwrite_button is not None and clicked == overwrite_button:
                return plan.name, True
            return (plan.available_name, False) if clicked == proceed else None
        finally:
            msg_box.deleteLater()

    def _profile_import_scope(self) -> tuple[SessionToken, DependencyResolver | None]:
        return self._game_session.token, self.mod_service.resolver

    def _allow_game_import(self, plan: ProfileImport) -> bool:
        if not plan.game_mismatch:
            return True
        message = tr("import_game_id_mismatch").format(plan.profile.game_id, self.config_manager.get_game_id())
        QMessageBox.warning(self, tr("import_check_title"), message)
        return False

    def _review_profile_import(
        self, plan: ProfileImport, name: str, scope: tuple[SessionToken, DependencyResolver | None],
    ) -> ModProfile | None:
        selected = MissingModsDialog.review_profile_import(plan, name, self.base_font_size, self)
        if selected is None or scope != self._profile_import_scope():
            return None
        if any(self.mod_service.get_mod_by_id(mod_id) is None for mod_id in selected.values()):
            QMessageBox.warning(self, tr("import_check_title"), tr("profile_replacement_unavailable"))
            return None
        return plan.with_replacements(selected)

    def _apply_profile_import(self, name: str, profile: ModProfile, *, overwrite: bool,
                              current_version: str, status_key: str) -> None:
        saved = self.config_manager.commit_profile_import(
            name, profile, self.mod_service.get_mod_by_id, overwrite=overwrite, current_version=current_version,
        )
        if saved is None:
            QMessageBox.warning(self, tr("error_title"), tr("error_save_profile"))
            return
        self._refresh_profiles(name)
        self._on_profile_changed(name, skip_unsaved_check=True)
        self.status_bar.showMessage(tr(status_key).format(name))

    def _export_mod_metadata(self):
        scope = self._profile_import_scope()
        file_path, _ = QFileDialog.getSaveFileName(self, tr("export_mod_metadata"), "", "JSON Files (*.json)")
        if not file_path or scope != self._profile_import_scope():
            return
        if not self.mod_manager.export_metadata(file_path):
            QMessageBox.warning(self, tr("error_title"), tr("export_failed"))
            return
        self.status_bar.showMessage(tr("metadata_exported"))

    def _import_mod_metadata(self):
        scope = self._profile_import_scope()
        file_path, _ = QFileDialog.getOpenFileName(self, tr("import_mod_metadata"), "", "JSON Files (*.json)")
        if not file_path or scope != self._profile_import_scope():
            return
        try:
            updated = self.mod_manager.import_metadata(file_path)
        except Exception as error:
            logger.exception("Failed to import metadata from %s", file_path)
            QMessageBox.warning(self, tr("error_title"), str(error))
            return
        if updated is None:
            QMessageBox.warning(self, tr("error_title"), tr("error_import_profile"))
            return
        if updated:
            self._refresh_list_items(updated)
            self._mod_update_view.refresh_mod_names(updated)
            if self.info_panel.get_current_mod_id() in updated:
                self.info_panel.refresh_theme()
            self._update_all_list_statistics()
        self.status_bar.showMessage(tr("metadata_imported", len(updated)))

    def _refresh_profiles(self, current_name: str = None):
        profiles = self.config_manager.get_all_profiles()
        self.profile_bar.set_profiles(list(profiles.keys()), current_name)

    def _refresh_profile_combo(self):
        profiles = self.config_manager.get_all_profiles()
        result = self.config_manager.restore_last_profile_with_fallback()
        if result:
            profile_name, profile = result
            self.profile_bar.set_profiles(list(profiles.keys()), profile_name)
            self.current_profile = profile
            self.current_profile_name = profile_name
        else:
            self.profile_bar.set_profiles(list(profiles.keys()))
            self.current_profile = None
            self.current_profile_name = ""
        self._set_profile_options(None)
        if self.config_manager.profile_selection_pending:
            self._offer_profile_selection_retry()
