import logging
from functools import partial

from PyQt6.QtCore import QSignalBlocker, Qt
from PyQt6.QtWidgets import QToolBar, QWidget, QSizePolicy, QPushButton, QLabel, QTabBar

from plugin_system.plugin_loader import get_plugin_loader
from ui.i18n import tr
from ui.plugin_compatibility import warn_plugin_compatibility
from ui.styles import FontSize, get_calculated_font_size
from ui.toast_widget import ToastManager
from yh_mods_manager_sdk.ui_enums import PropertyName, ButtonType, LaunchMethod
from ui.ui_enums import LabelType
from ui.widgets.profile_bar import ProfileBar
from yh_mods_manager_sdk import PluginPage, PluginPageContext
from ui.widgets.toggle_lists import ToggleLists

logger = logging.getLogger(__name__)


class ToolBarMixin:
    def _create_tool_bar(self):
        toolbar = QToolBar(tr("toolbar_main"))
        self.addToolBar(toolbar)

        self.scan_btn = QPushButton(tr("refresh_mods"))
        self.scan_btn.clicked.connect(self._scan_mods)
        self.scan_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.STANDARD.value)
        toolbar.addWidget(self.scan_btn)
        toolbar.addSeparator()

        self.simple_sort_btn = QPushButton(tr("simple_sort"))
        self.simple_sort_btn.clicked.connect(self._simple_sort)
        self.simple_sort_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.STANDARD.value)
        toolbar.addWidget(self.simple_sort_btn)

        self.check_issues_btn = QPushButton(tr("check_issues"))
        self.check_issues_btn.clicked.connect(self._check_issues)
        self.check_issues_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.STANDARD.value)
        toolbar.addWidget(self.check_issues_btn)

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        toolbar.addWidget(spacer)

        self.game_info_label = QLabel()
        self.game_info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.game_info_label.setProperty(PropertyName.LABEL_TYPE.value, LabelType.GAME_INFO.value)
        font = self.game_info_label.font()
        font.setPointSize(get_calculated_font_size(self.base_font_size, FontSize.MEDIUM))
        font.setBold(True)
        self.game_info_label.setFont(font)
        toolbar.addWidget(self.game_info_label)

        spacer2 = QWidget()
        spacer2.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        toolbar.addWidget(spacer2)

        self.launch_native_btn = QPushButton(tr("launch_game_native"))
        self.launch_native_btn.clicked.connect(self._launch_game_native)
        self.launch_native_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.STANDARD.value)
        toolbar.addWidget(self.launch_native_btn)

        self.launch_steam_btn = QPushButton(tr("launch_game_steam"))
        self.launch_steam_btn.clicked.connect(self._launch_game_steam)
        self.launch_steam_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.STANDARD.value)
        toolbar.addWidget(self.launch_steam_btn)

        toolbar.addSeparator()

        self._switch_view_btn = QPushButton(tr("switch_to_update_view"))
        self._switch_view_btn.clicked.connect(self._toggle_view)
        self._switch_view_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.STANDARD.value)
        self._switch_view_action = toolbar.addWidget(self._switch_view_btn)

        self._page_tabs = QTabBar()
        self._page_tabs.setExpanding(False)
        self._page_tabs.currentChanged.connect(self._show_page_tab)
        self._page_tabs_action = toolbar.addWidget(self._page_tabs)
        self._page_tabs_action.setVisible(False)
        self._game_pages: dict[str, PluginPage] = {}
        self._game_page_widgets: dict[str, QWidget] = {}

        margin_spacer = QWidget()
        margin_spacer.setFixedWidth(8)
        toolbar.addWidget(margin_spacer)

        self._update_game_info_label()

    def _update_game_info_label(self):
        if not self.game_adapter:
            self.game_info_label.setText("")
            return

        game_name = self.config_manager.get_display_game_name() if self.config_manager else ""
        if not game_name:
            game_info = self.game_adapter.get_game_info()
            game_name = game_info.default_name if game_info else self.game_adapter.game_id
        game_version = self.mod_manager.game_version

        if game_version:
            if not game_version.startswith("v") and not game_version.startswith("V"):
                game_version = f"v{game_version}"
            self.game_info_label.setText(f"{game_name}  |  {game_version}")
        else:
            self.game_info_label.setText(game_name)

    def _toggle_view(self):
        if self._view_switcher.currentWidget() == self._main_view:
            self._view_switcher.setCurrentWidget(self._mod_update_view)
            self._switch_view_btn.setText(tr("switch_to_main_view"))
        else:
            self._view_switcher.setCurrentWidget(self._main_view)
            self._switch_view_btn.setText(tr("switch_to_update_view"))

    def _refresh_game_pages(self):
        # Cached widgets belong to the active game and its configured paths.
        if self._view_switcher.currentWidget() in self._game_page_widgets.values():
            self._view_switcher.setCurrentWidget(self._main_view)
        for widget in self._game_page_widgets.values():
            self._view_switcher.removeWidget(widget)
            widget.deleteLater()
        self._game_page_widgets.clear()
        self._game_pages.clear()

        try:
            pages = self.game_adapter.get_pages(self._manager_collection) if self.game_adapter else []
            self._game_pages = {page.id: page for page in pages if isinstance(page, PluginPage) and page.id}
        except Exception:
            logger.exception("Failed to get pages from the active game plugin")

        showing_updates = self._view_switcher.currentWidget() is self._mod_update_view
        tabs = self._page_tabs
        with QSignalBlocker(tabs):
            while tabs.count():
                tabs.removeTab(tabs.count() - 1)
            if self._game_pages:
                for page in self._game_pages.values():
                    if page.before_mod_sort:
                        tabs.setTabData(tabs.addTab(page.title), page.id)
                self._mod_sort_tab = tabs.addTab(tr("switch_to_main_view"))
                self._mod_update_tab = tabs.addTab(tr("switch_to_update_view"))
                for page in self._game_pages.values():
                    if not page.before_mod_sort:
                        tabs.setTabData(tabs.addTab(page.title), page.id)
                tabs.setCurrentIndex(self._mod_update_tab if showing_updates else self._mod_sort_tab)
        self._page_tabs_action.setVisible(bool(self._game_pages))
        self._switch_view_action.setVisible(not self._game_pages)
        label = "switch_to_main_view" if showing_updates else "switch_to_update_view"
        self._switch_view_btn.setText(tr(label))

    def _show_page_tab(self, index: int):
        if index < 0 or self._close_prepared or self._pending_game_switch:
            return
        if index == self._mod_sort_tab:
            self._view_switcher.setCurrentWidget(self._main_view)
            return
        if index == self._mod_update_tab:
            self._view_switcher.setCurrentWidget(self._mod_update_view)
            return

        page_id = self._page_tabs.tabData(index)
        page = self._game_pages.get(page_id)
        if page is None:
            return
        widget = self._game_page_widgets.get(page_id)
        if widget is None:
            try:
                context = PluginPageContext(
                    create_toggle_lists=lambda left, right: ToggleLists(
                        left, right, self.base_font_size,
                        get_metadata=partial(self.mod_manager.get_page_item_metadata, page_id),
                    ),
                    get_profile_options=self._get_profile_options,
                    set_profile_options=self._set_profile_options,
                    save_profile=self._save_current_profile,
                    profile_options_changed=self.profile_options_changed,
                )
                widget = page.widget_factory(context)
                if not isinstance(widget, QWidget) or widget.parent() is not None:
                    raise TypeError("A plugin page factory must return a new QWidget without a parent")
                if page.details_signal:
                    signal = page.details_signal(widget)
                    if signal is not None:
                        widget = self._add_page_details(page_id, widget, signal)
                self._view_switcher.addWidget(widget)
                self._game_page_widgets[page_id] = widget
            except Exception as error:
                logger.exception("Failed to create game plugin page %s", page_id)
                ToastManager.show(tr("plugin.operation_failed").format(e=error))
                self._page_tabs.setCurrentIndex(self._mod_sort_tab)
                return
        self._view_switcher.setCurrentWidget(widget)
        loader = get_plugin_loader()
        warn_plugin_compatibility(self, loader, loader.get_current_plugin_info())

    def _create_profile_bar(self) -> ProfileBar:
        self.profile_bar = ProfileBar(self.base_font_size)
        self.profile_bar.profile_changed.connect(self._on_profile_changed)
        self.profile_bar.new_profile_clicked.connect(self._create_new_profile)
        self.profile_bar.save_profile_clicked.connect(self._save_current_profile)
        self.profile_bar.rename_profile_clicked.connect(self._rename_current_profile)
        self.profile_bar.delete_profile_clicked.connect(self._delete_current_profile)
        return self.profile_bar

    def _refresh_toolbar_button_styles(self):
        for btn in [self.scan_btn, self.simple_sort_btn, self.check_issues_btn, self.launch_native_btn,
                    self.launch_steam_btn]:
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _launch_game(self, launch_method: LaunchMethod):
        """通用游戏启动方法

        Args:
            launch_method: LaunchMethod.NATIVE 或 LaunchMethod.STEAM
        """
        from PyQt6.QtWidgets import QMessageBox

        if launch_method == LaunchMethod.NATIVE:
            game_dir_path = self.config_manager.get_game_dir_path()
            if not game_dir_path:
                QMessageBox.warning(self, tr("error_title"), tr("msg_no_game_dir_path"))
                return

        token = self._game_session.token
        if not self._save_current_profile(notify_plugins=False) or token != self._game_session.token:
            return

        try:
            success, error_msg = self.game_adapter.launch_game(launch_method, self._manager_collection)
        except Exception as error:
            logger.exception("Game plugin failed to launch the game using %s", launch_method.value)
            QMessageBox.warning(self, tr("error_title"), tr("plugin.operation_failed").format(e=error))
            return

        if success:
            logger.info(f"launch_game_{launch_method.value}: {success}, {error_msg}")
            if error_msg:
                QMessageBox.information(self, tr("game_plugins"), error_msg)
        else:
            logger.warning(f"launch_game_{launch_method.value}: {success}, {error_msg}")
            fallback = "game_exe_not_found" if launch_method == LaunchMethod.NATIVE else "steam_launch_failed"
            QMessageBox.warning(self, tr("error_title"), tr(error_msg or fallback))

    def _launch_game_native(self):
        self._launch_game(LaunchMethod.NATIVE)

    def _launch_game_steam(self):
        self._launch_game(LaunchMethod.STEAM)

    def _show_settings_dialog(self):
        from ui.dialogs.settings_dialog import SettingsDialog
        dialog = SettingsDialog(self, self.config_manager)
        dialog.config_changed.connect(self._refresh_info_panels)
        dialog.steam_monitor_changed.connect(self._mod_update_view.on_steam_monitor_setting_changed)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
        self._refresh_info_panels()
