import logging
from typing import Dict

from PyQt6.QtGui import QAction, QActionGroup
from PyQt6.QtWidgets import QMenu

from plugin_system.plugin_loader import get_plugin_loader
from ui.i18n import tr
from ui.plugin_compatibility import warn_plugin_compatibility
from ui.toast_widget import ToastManager
from yh_mods_manager_sdk import GameSettingChoice

logger = logging.getLogger(__name__)


class MenuMixin:
    _plugin_menu_actions: Dict[str, QAction]
    _feature_plugin_menu_actions: Dict[str, QAction]

    def _create_menu_bar(self):
        menubar = self.menuBar()

        game_settings_action = QAction(tr("game_settings"), self)
        game_settings_action.triggered.connect(self._select_game_dir_path)
        menubar.addAction(game_settings_action)

        self._game_menu = menubar.addMenu("")
        self._refresh_game_menu()

        profile_menu = menubar.addMenu(tr("menu_profile"))
        new_profile_action = QAction(tr("new_profile"), self)
        new_profile_action.triggered.connect(self._create_new_profile)
        profile_menu.addAction(new_profile_action)

        save_profile_action = QAction(tr("save_profile"), self)
        save_profile_action.triggered.connect(self._save_current_profile)
        profile_menu.addAction(save_profile_action)
        profile_menu.addAction(tr("profile_compare"), self._compare_saved_profile)
        profile_menu.addAction(tr("profile_history"), self._restore_profile_checkpoint)
        profile_menu.addAction(tr("profile_sort_undo"), self._undo_simple_sort)
        profile_menu.addSeparator()

        export_action = QAction(tr("export_profile"), self)
        export_action.triggered.connect(lambda: self._export_profile())
        profile_menu.addAction(export_action)
        self._profile_export_action = QAction(self)
        self._profile_export_action.triggered.connect(lambda: self._export_profile(self._profile_export))
        profile_menu.addAction(self._profile_export_action)

        import_action = QAction(tr("import_profile"), self)
        import_action.triggered.connect(lambda: self._import_profile())
        profile_menu.addAction(import_action)
        self._profile_import_action = QAction(self)
        self._profile_import_action.triggered.connect(lambda: self._import_profile(self._profile_import))
        profile_menu.addAction(self._profile_import_action)
        profile_menu.addSeparator()

        export_metadata_action = QAction(tr("export_mod_metadata"), self)
        export_metadata_action.triggered.connect(self._export_mod_metadata)
        profile_menu.addAction(export_metadata_action)

        import_metadata_action = QAction(tr("import_mod_metadata"), self)
        import_metadata_action.triggered.connect(self._import_mod_metadata)
        profile_menu.addAction(import_metadata_action)
        profile_menu.addSeparator()

        self.import_from_save_action = QAction(tr("import_from_save"), self)
        self.import_from_save_action.triggered.connect(self._import_from_save)
        profile_menu.addAction(self.import_from_save_action)

        profile_menu.addSeparator()
        profile_menu.addAction(tr("manager_backup_export"), self._export_manager_backup)

        self._plugin_menu = menubar.addMenu(tr("game_plugins"))
        self._plugin_menu_actions: Dict[str, QAction] = {}

        self._tools_menu = menubar.addMenu(tr("menu_tools"))
        self._feature_plugin_menu_actions: Dict[str, QAction] = {}

        settings_action = QAction(tr("settings"), self)
        settings_action.triggered.connect(self._show_settings_dialog)
        menubar.addAction(settings_action)

        help_menu = menubar.addMenu(tr("menu_help"))
        search_tags_action = QAction(tr("search_tags_title"), self)
        search_tags_action.triggered.connect(self._show_search_tags)
        help_menu.addAction(search_tags_action)
        help_menu.addSeparator()
        about_action = QAction(tr("about"), self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)

        self._refresh_plugin_menu()
        self._refresh_feature_plugins_menu()

    def _refresh_game_menu(self):
        loader = get_plugin_loader()
        active_adapter = self.game_adapter
        active_name = self._game_display_name(active_adapter) if active_adapter is not None else ""
        self._game_menu.setTitle(active_name or tr("switch_game"))
        self._game_menu.clear()
        for plugin_id in loader.get_available_game_plugins():
            adapter = loader.get_adapter(plugin_id)
            if adapter is None:
                continue
            selected = adapter is active_adapter
            action = self._game_menu.addAction(active_name if selected else self._game_display_name(adapter))
            action.setCheckable(True)
            action.setChecked(selected)
            action.triggered.connect(
                lambda checked, item=action, target=plugin_id, active=selected:
                self._select_game_from_menu(item, target, active)
            )
        self._game_menu.setEnabled(len(self._game_menu.actions()) > 1)

    def _select_game_from_menu(self, action: QAction, plugin_id: str, selected: bool):
        action.setChecked(selected)
        self._switch_game(plugin_id)

    def _refresh_plugin_menu(self):
        self._plugin_menu.clear()
        self._plugin_menu_actions.clear()
        managers = self._manager_collection
        self._profile_export = self._refresh_profile_action(self._profile_export_action, "get_profile_export", managers)
        self._profile_import = self._refresh_profile_action(self._profile_import_action, "get_profile_import", managers)

        if not self.game_adapter:
            no_plugin_action = self._plugin_menu.addAction(tr("no_plugin_loaded"))
            no_plugin_action.setEnabled(False)
            return

        try:
            for choice in self.game_adapter.get_game_setting_choices(managers):
                self._add_game_setting_menu(choice)
        except Exception:
            logger.exception("Failed to load the game plugin's setting choices")

        try:
            for item in self.game_adapter.get_menu_items():
                self._add_plugin_menu_item(self._plugin_menu, item)
        except (Exception, SystemExit):
            logger.exception("Failed to load game plugin menu items")

        if self._plugin_menu.isEmpty():
            no_menu_action = self._plugin_menu.addAction(tr("no_plugin_menu"))
            no_menu_action.setEnabled(False)

    def _refresh_profile_action(self, action: QAction, method: str, managers):
        option = None
        if self.game_adapter:
            try:
                option = getattr(self.game_adapter, method)(managers)
            except Exception:
                logger.exception("Failed to load the game plugin's %s", method)
        action.setVisible(option is not None)
        if option is not None:
            action.setText(option.title)
        return option

    def _add_game_setting_menu(self, choice: GameSettingChoice):
        submenu = self._plugin_menu.addMenu(choice.title)
        group = QActionGroup(submenu)
        options = {}
        for value, title in choice.options:
            action = submenu.addAction(title)
            action.setCheckable(True)
            action.setData(value)
            group.addAction(action)
            options[value] = action

        def refresh_selection():
            value = self.config_manager.get_game_setting(choice.key, choice.default)
            selected = options.get(value) if isinstance(value, str) else None
            (selected or options[choice.default]).setChecked(True)

        def save_selection(action):
            if not self._save_game_setting_choices({choice.key: action.data()}):
                refresh_selection()

        refresh_selection()
        submenu.aboutToShow.connect(refresh_selection)
        group.triggered.connect(save_selection)

    def _add_plugin_menu_item(self, parent_menu: QMenu, item, plugin_id: str = None, *, record_actions: bool = True):
        """通用菜单项递归构建方法

        Args:
            parent_menu: 父菜单
            item: 菜单项数据
            plugin_id: 功能插件ID，为None时表示游戏插件
        """
        if item.separator_before:
            parent_menu.addSeparator()

        if item.submenu_items:
            submenu = parent_menu.addMenu(item.label)
            for sub_item in item.submenu_items:
                self._add_plugin_menu_item(submenu, sub_item, plugin_id, record_actions=record_actions)
        else:
            action = QAction(item.label, parent_menu)
            action.setEnabled(item.enabled)
            if item.shortcut:
                action.setShortcut(item.shortcut)

            action_id = item.action_id or item.id
            if plugin_id:
                action.triggered.connect(
                    lambda checked, aid=action_id, pid=plugin_id: self._on_feature_plugin_menu_action(pid, aid))
                if record_actions:
                    self._feature_plugin_menu_actions[action_id] = action
            else:
                action.triggered.connect(lambda checked, aid=action_id: self._on_plugin_menu_action(aid))
                if record_actions:
                    self._plugin_menu_actions[action_id] = action

            parent_menu.addAction(action)

    def _on_plugin_menu_action(self, action_id: str):
        if not self.game_adapter:
            return

        token = self._game_session.token
        try:
            result = self.game_adapter.on_menu_action(action_id, self._manager_collection)
            if result is None:
                return
            refresh_mods = result.data.get("refresh_mods")
            refresh_profiles = result.data.get("refresh_profiles")
            message = result.message
        except (Exception, SystemExit) as error:
            logger.exception("Game plugin menu action failed")
            ToastManager.show(tr("plugin.operation_failed").format(e=error))
            return

        if token != self._game_session.token:
            return
        if refresh_mods:
            self._scan_mods()
        if refresh_profiles:
            self._refresh_profile_combo()
        if message:
            ToastManager.show(str(message))

    def _refresh_feature_plugins_menu(self):
        self._tools_menu.clear()
        self._feature_plugin_menu_actions.clear()

        loader = get_plugin_loader()
        feature_plugins = loader.get_available_feature_plugins()

        if not feature_plugins:
            no_plugins_action = self._tools_menu.addAction(tr("no_feature_plugins"))
            no_plugins_action.setEnabled(False)
            return

        for plugin_id, feature_plugin in feature_plugins.items():
            try:
                if feature_plugin.is_initialized():
                    for item in feature_plugin.get_menu_items():
                        self._add_plugin_menu_item(self._tools_menu, item, plugin_id)
            except (Exception, SystemExit):
                logger.exception("Failed to load menu items for feature plugin %s", plugin_id)

    def _on_feature_plugin_menu_action(self, plugin_id: str, action_id: str):
        loader = get_plugin_loader()
        feature_plugin = loader.get_available_feature_plugins().get(plugin_id)

        if not feature_plugin:
            return

        token = self._game_session.token
        warn_plugin_compatibility(self, loader, loader.get_plugin_info(plugin_id))
        if (token != self._game_session.token
                or loader.get_available_feature_plugins().get(plugin_id) is not feature_plugin):
            return

        try:
            result = feature_plugin.on_menu_action(action_id, self._manager_collection)
            if result is None:
                return
            message = result.data.get("message") or result.message
            refresh = result.success and result.data.get("refresh_ui")
        except (Exception, SystemExit) as error:
            logger.exception("Feature plugin menu action failed for %s", plugin_id)
            ToastManager.show(tr("feature_plugin.operation_failed").format(e=error))
            return

        if token != self._game_session.token:
            return
        if message:
            ToastManager.show(str(message))
        if refresh:
            self._refresh_feature_plugins_menu()

    def _show_search_tags(self):
        from ui.dialogs.search_tags_dialog import SearchTagsDialog
        dialog = SearchTagsDialog(self, self.base_font_size)
        dialog.show()

    def _show_about(self):
        from ui.dialogs.about_dialog import AboutDialog
        dialog = AboutDialog(self, self.base_font_size)
        dialog.changelog_requested.connect(self._show_changelog)
        dialog.exec()

    def _show_changelog(self):
        from ui.dialogs.update_dialog import ChangelogDialog
        dialog = ChangelogDialog(self)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
