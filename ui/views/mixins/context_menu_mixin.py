import logging
from functools import partial
from typing import List, Optional, Set

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QMessageBox, QMenu

from core.mod_copy import copy_mods
from plugin_system.plugin_loader import get_plugin_loader
from yh_mods_manager_sdk import Mod, ModType, ModIssueStatus, PluginBase
from yh_mods_manager_sdk.enum_extension import EnumExtension
from ui.dialogs.background_task_dialog import run_background_task
from ui.i18n import tr
from ui.plugin_compatibility import warn_plugin_compatibility
from ui.toast_widget import ToastManager
from utils.mod_ui_utils import ModUIUtils

logger = logging.getLogger(__name__)


class ContextMenuMixin:
    def _show_mod_context_menu(self, pos):
        item = self.sender().itemAt(pos)
        if not item:
            return

        selected_mods = self._get_selected_mods_for_context_menu(item)
        if not selected_mods:
            return

        is_multi_select = len(selected_mods) > 1
        menu = QMenu(self)

        try:
            self._add_enable_disable_actions(menu, selected_mods, is_multi_select)
            menu.addSeparator()

            self._add_tag_actions(menu, selected_mods, is_multi_select)
            self._add_color_actions(menu, selected_mods, is_multi_select)
            self._add_ignore_issue_actions(menu, selected_mods, is_multi_select)
            menu.addSeparator()

            self._add_copy_actions(menu, selected_mods, is_multi_select)
            self._add_open_actions(menu, selected_mods, is_multi_select)
            menu.addSeparator()

            self._add_delete_actions(menu, selected_mods, is_multi_select)
            self._add_plugin_menu_items(menu, selected_mods)
            menu.exec(self.sender().mapToGlobal(pos))
        finally:
            menu.deleteLater()

    def _context_mods_are_current(self, token, mods: List[Mod]) -> bool:
        return token == self._game_session.token and all(
            self.mod_service.get_mod_by_id(mod.id) is mod for mod in mods
        )

    def _bind_mod_menu_action(self, action, mods: List[Mod], callback):
        token = self._game_session.token

        def invoke():
            if self._context_mods_are_current(token, mods):
                callback()

        action.triggered.connect(invoke)

    def _get_selected_mods_for_context_menu(self, clicked_item) -> List[Mod]:
        if not clicked_item.isSelected():
            return [clicked_item.mod]

        items = clicked_item.listWidget().selected_items_in_order()
        return [mod for item in items if (mod := self.mod_service.get_mod_by_id(item.mod.id)) is not None]

    def _add_enable_disable_actions(self, menu: QMenu, selected_mods: List[Mod], is_multi_select: bool):
        deletable_mods = [m for m in selected_mods if m.mod_type not in (ModType.CORE, ModType.DLC)]
        if not deletable_mods:
            return

        mod_ids = [mod.id for mod in deletable_mods]
        if self.sender() == self.disabled_list:
            action = menu.addAction(tr("enable"))
            callback = self._enable_mods
        else:
            action = menu.addAction(tr("disable"))
            callback = self._disable_mods
        self._bind_mod_menu_action(action, deletable_mods, partial(callback, mod_ids))

    def _add_tag_actions(self, menu: QMenu, selected_mods: List[Mod], is_multi_select: bool):
        add_tag_menu = menu.addMenu(tr("add_common_tag"))
        enabled_tags = self.user_config.get_enabled_tags()
        if enabled_tags:
            for tag_config in enabled_tags:
                display_name = tr(tag_config.name) if tag_config.name.startswith("tag_") else tag_config.name
                tag_action = add_tag_menu.addAction(display_name)
                self._bind_mod_menu_action(tag_action, selected_mods,
                                           partial(self._batch_add_tag_to_mods, selected_mods, tag_config.name))
        else:
            no_tag_action = add_tag_menu.addAction(tr("no_common_tags"))
            no_tag_action.setEnabled(False)

        remove_tag_menu = menu.addMenu(tr("remove_common_tag"))
        if enabled_tags:
            for tag_config in enabled_tags:
                display_name = tr(tag_config.name) if tag_config.name.startswith("tag_") else tag_config.name
                tag_action = remove_tag_menu.addAction(display_name)
                self._bind_mod_menu_action(tag_action, selected_mods,
                                           partial(self._batch_remove_tag_from_mods, selected_mods, tag_config.name))
        else:
            no_tag_action = remove_tag_menu.addAction(tr("no_common_tags"))
            no_tag_action.setEnabled(False)

    def _add_color_actions(self, menu: QMenu, selected_mods: List[Mod], is_multi_select: bool):
        color_menu = menu.addMenu(tr("set_color"))
        no_color_action = color_menu.addAction(tr("no_color"))
        self._bind_mod_menu_action(no_color_action, selected_mods,
                                   partial(self._batch_set_mod_color, selected_mods, None))
        color_menu.addSeparator()
        enabled_colors = self.user_config.get_enabled_colors()
        for color_option in enabled_colors:
            display_name = tr(color_option.name_key)
            color_action = color_menu.addAction(display_name)
            self._bind_mod_menu_action(color_action, selected_mods,
                                       partial(self._batch_set_mod_color, selected_mods, color_option.color))

    def _add_ignore_issue_actions(self, menu: QMenu, selected_mods: List[Mod], is_multi_select: bool):
        ignore_menu = menu.addMenu(tr("ignore_issue"))

        for issue_status in EnumExtension.PREDEFINE_MOD_ISSUES_STATUS:
            display_name = tr(EnumExtension.get_issue_label_key(issue_status))
            action = ignore_menu.addAction(display_name)
            self._bind_mod_menu_action(action, selected_mods,
                                       partial(self._batch_set_ignored_issue, selected_mods, issue_status, True))

        clear_ignore_menu = menu.addMenu(tr("clear_ignore_issue"))

        for issue_status in EnumExtension.PREDEFINE_MOD_ISSUES_STATUS:
            display_name = tr(EnumExtension.get_issue_label_key(issue_status))
            action = clear_ignore_menu.addAction(display_name)
            self._bind_mod_menu_action(action, selected_mods,
                                       partial(self._batch_set_ignored_issue, selected_mods, issue_status, False))

    def _add_copy_actions(self, menu: QMenu, selected_mods: List[Mod], is_multi_select: bool):
        if is_multi_select:
            return

        mod = selected_mods[0]
        copy_name_action = menu.addAction(tr("copy_mod_name"))
        copy_name_action.triggered.connect(lambda: self._copy_mod_name(mod))

        copy_id_action = menu.addAction(tr("copy_mod_id"))
        copy_id_action.triggered.connect(lambda: self._copy_mod_id(mod.id))

        if mod.custom_color:
            menu.addSeparator()
            copy_color_action = menu.addAction(tr("copy_mod_color"))
            copy_color_action.triggered.connect(lambda: self._copy_mod_color(mod.custom_color))

    @staticmethod
    def _copy_mod_name(mod: Mod):
        from PyQt6.QtWidgets import QApplication
        clipboard = QApplication.clipboard()
        clipboard.setText(mod.name)
        ToastManager.show(tr("copied_to_clipboard").format(mod.name))

    @staticmethod
    def _copy_mod_id(mod_id: str):
        from PyQt6.QtWidgets import QApplication
        clipboard = QApplication.clipboard()
        clipboard.setText(mod_id)
        ToastManager.show(tr("copied_to_clipboard").format(mod_id))

    @staticmethod
    def _add_open_actions(menu: QMenu, selected_mods: List[Mod], is_multi_select: bool):
        if is_multi_select:
            return

        mod = selected_mods[0]

        open_folder_action = menu.addAction(tr("open_local_folder"))
        open_folder_action.triggered.connect(lambda: ModUIUtils.open_mod_folder(mod))

        if mod.source.is_steam_workshop:
            open_workshop_action = menu.addAction(tr("open_workshop_page"))
            open_workshop_action.triggered.connect(lambda: ModUIUtils.open_workshop_page(mod))

    def _add_delete_actions(self, menu: QMenu, selected_mods: List[Mod], is_multi_select: bool):
        deletable_mods = [m for m in selected_mods if m.mod_type not in (ModType.CORE, ModType.DLC)]
        if not deletable_mods:
            return

        delete_action = menu.addAction(tr("delete_mod"))
        self._bind_mod_menu_action(delete_action, deletable_mods,
                                   partial(self._batch_delete_mods_with_confirm, deletable_mods))

    def _add_plugin_menu_items(self, menu: QMenu, selected_mods: List[Mod]):
        providers = [(None, self.game_adapter)] if self.game_adapter else []
        providers.extend(get_plugin_loader().get_available_feature_plugins().items())
        for plugin_id, provider in providers:
            try:
                get_items = provider.get_context_menu_items
                if get_items is PluginBase.get_context_menu_items:
                    continue
                items = get_items(copy_mods(selected_mods), self._manager_collection)
                if not items:
                    continue
                menu.addSeparator()
                for item in items:
                    action_id = item.get("action_id")
                    label = item.get("label")
                    if not action_id or not label:
                        continue
                    action = menu.addAction(label)
                    action.setEnabled(item.get("enabled", True))
                    callback = partial(self._run_plugin_context_action, provider, plugin_id, action_id, selected_mods)
                    self._bind_mod_menu_action(action, selected_mods, callback)
            except (Exception, SystemExit):
                logger.exception("Failed to build context menu for plugin %s", provider.PLUGIN_ID)

    def _run_plugin_context_action(self, provider, plugin_id: str | None, action_id: str, selected_mods: List[Mod]):
        if plugin_id is None:
            if self.game_adapter is not provider:
                return
        else:
            loader = get_plugin_loader()
            if loader.get_available_feature_plugins().get(plugin_id) is not provider:
                return
            token = self._game_session.token
            warn_plugin_compatibility(self, loader, loader.get_plugin_info(plugin_id))
            if (not self._context_mods_are_current(token, selected_mods)
                    or loader.get_available_feature_plugins().get(plugin_id) is not provider):
                return
        try:
            provider.on_mod_list_action(action_id, copy_mods(selected_mods), self._manager_collection)
        except (Exception, SystemExit) as error:
            logger.exception("Plugin %s context menu action failed", provider.PLUGIN_ID)
            key = "plugin.operation_failed" if plugin_id is None else "feature_plugin.operation_failed"
            ToastManager.show(tr(key).format(e=error))

    def _refresh_edited_mods(self, mod_ids: set[str]):
        self._refresh_list_items(mod_ids)
        if self.info_panel.get_current_mod_id() in mod_ids:
            self.info_panel.refresh_theme()

    def _batch_add_tag_to_mods(self, mods: List[Mod], tag: str):
        updated = {mod.id for mod in mods if self.mod_manager.add_tag_to_mod(mod.id, tag)}
        if updated:
            self._refresh_edited_mods(updated)

            if len(mods) == 1:
                ToastManager.show(tr("tag_added_success").format(tag, mods[0].display_name))
            else:
                ToastManager.show(tr("batch_tag_added_success").format(tag, len(updated), len(mods)))

    def _batch_remove_tag_from_mods(self, mods: List[Mod], tag: str):
        updated = {mod.id for mod in mods if self.mod_manager.remove_tag_from_mod(mod.id, tag)}
        if updated:
            self._refresh_edited_mods(updated)

            if len(mods) == 1:
                ToastManager.show(tr("tag_removed_success").format(tag, mods[0].display_name))
            else:
                ToastManager.show(tr("batch_tag_removed_success").format(tag, len(updated), len(mods)))

    def _batch_set_ignored_issue(self, mods: List[Mod], issue: ModIssueStatus, ignored: bool):
        operations = [(mod.id, issue, ignored) for mod in mods]
        affected_ids = self.mod_manager.batch_set_ignored_issues(operations)

        if affected_ids:
            self._refresh_edited_mods(set(affected_ids))
            self._update_all_list_statistics()

            action_text = tr("issue_ignored") if ignored else tr("issue_unignored")
            if len(mods) == 1:
                ToastManager.show(tr("issue_ignore_set_success").format(mods[0].display_name, action_text))
            else:
                ToastManager.show(tr("batch_issue_ignore_set_success").format(len(affected_ids), action_text))

    def _batch_set_mod_color(self, mods: List[Mod], color: Optional[str]):
        updated = {mod.id for mod in mods if self.mod_manager.set_mod_color(mod.id, color)}
        if updated:
            self._refresh_edited_mods(updated)

            if len(mods) == 1:
                color_text = color if color else tr("no_color")
                ToastManager.show(tr("color_set_success").format(color_text, mods[0].display_name))
            else:
                color_text = color if color else tr("no_color")
                ToastManager.show(tr("batch_color_set_success").format(color_text, len(updated), len(mods)))

    @staticmethod
    def _copy_mod_color(color: str):
        from PyQt6.QtWidgets import QApplication
        clipboard = QApplication.clipboard()
        clipboard.setText(color)
        ToastManager.show(tr("copied_to_clipboard").format(color))

    def _batch_delete_mods_with_confirm(self, mods: List[Mod]):
        if not mods:
            return
        token = self._game_session.token

        count = len(mods)
        if count == 1:
            message = tr("confirm_delete_mod").format(mods[0].display_name)
        else:
            mod_names = ", ".join([m.display_name for m in mods[:5]])
            if count > 5:
                mod_names += f" ... ({count - 5} more)"
            message = tr("confirm_delete_mods").format(count, mod_names)

        reply = QMessageBox.question(
            self,
            tr("confirm_delete"),
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )

        if reply == QMessageBox.StandardButton.Yes and self._context_mods_are_current(token, mods):
            if (not self._scan_coordinator.is_idle or self._scan_ui_state is not None
                    or self._scan_render_state is not None):
                QMessageBox.information(self, tr("info"), tr("scan_mods_loading"))
                return
            try:
                result = self.mod_service.delete_mods(
                    [mod.id for mod in mods], run_io=lambda task: run_background_task(self, tr("delete_mod"), task),
                )
            except OSError as error:
                QMessageBox.warning(self, tr("error_title"), str(error))
                return
            if token != self._game_session.token:
                return
            success_count = len(result.affected_mods)
            failed_count = len(result.errors)

            if (change := result.change) is not None:
                self._refresh_mod_lists(change.enabled_order_changed, change.disabled_order_changed,
                                        catalog_changed=True)
            if success_count > 0:
                if count == 1:
                    ToastManager.show(tr("mod_deleted_success").format(mods[0].display_name))
                else:
                    ToastManager.show(tr("batch_mod_deleted_success").format(success_count))

            if failed_count > 0:
                dialog = QMessageBox(QMessageBox.Icon.Warning, tr("error_title"),
                                      tr("batch_mod_delete_partial_failed").format(failed_count), parent=self)
                dialog.setTextFormat(Qt.TextFormat.PlainText)
                dialog.setDetailedText("\n".join(result.errors))
                try:
                    dialog.exec()
                finally:
                    dialog.deleteLater()
