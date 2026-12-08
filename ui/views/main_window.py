import logging
from functools import partial
from typing import Optional

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout,
    QSplitter, QDialog, QStatusBar, QProgressBar,
    QStackedWidget, QMessageBox, QMenu
)

from core.config_manager import ConfigManager
from core.event_bridge import connect_plugin_events
from core.event_bus import Event, EventType, PLUGIN_MOD_COMMAND
from core.game_session import GameSession, ScanApplication, SessionToken
from core.highlight_rule_manager import HighlightRuleManager
from core.manager_collection import ManagerCollection
from core.metadata_manager import GameMetadataManager, ModMetadataManager
from core.mod_filter_manager import ModFilterManager
from core.mod_manager import ModManager
from core.mod_service import ModService
from core.plugin_analysis_session import PluginAnalysisSession
from core.user_config_manager import init_user_config
from plugin_system.plugin_loader import get_plugin_loader
from plugin_system.plugin_ui import PluginPanelManager
from services import update_service
from ui.plugin_compatibility import show_installation_failure, show_plugin_removal_failure, warn_plugin_compatibility
from yh_mods_manager_sdk import ListType, ModProfile, PluginEventType, get_event_bus as get_plugin_event_bus
from ui.draggable_list import DraggableListWidget
from ui.dependency_lines import DependencyLinesWidget, DependencyLegendWidget
from ui.dialogs.game_settings_dialog import GameSettingsDialog
from ui.i18n import I18nManager, tr
from ui.styles import apply_theme, get_ui_constant
from ui.theme_manager import get_theme_manager
from ui.toast_widget import ToastManager
from ui.user_config_defaults import get_user_config_defaults
from ui.views.mixins import (
    MenuMixin, ToolBarMixin, ProfileMixin, ModOperationsMixin,
    ListRefreshMixin, DependencyMixin, SelectionMixin, ContextMenuMixin,
    GameSwitchMixin, SaveImportMixin, UnsavedChangesMixin
)
from ui.views.mod_update_view import ModUpdateView
from ui.widgets.info_panel import InfoPanel
from ui.widgets.list_panel import ListPanel
from ui.widgets.mod_list_item import DelegateDataProvider
from ui.widgets.mod_update_table import LoadingOverlay
from ui.widgets.toggle_lists import ToggleLists
from utils.debouncer import Debouncer
from utils.list_selection import ListSelectionManager
from utils.search import StructuredSearchParser
from workers.background_task_worker import BackgroundTaskWorker
from workers.scan_coordinator import ScanCoordinator
from workers.scan_worker import ScanResult

logger = logging.getLogger(__name__)


class MainWindow(
    MenuMixin,
    ToolBarMixin,
    ProfileMixin,
    ModOperationsMixin,
    ListRefreshMixin,
    DependencyMixin,
    SelectionMixin,
    ContextMenuMixin,
    GameSwitchMixin,
    SaveImportMixin,
    UnsavedChangesMixin,
    QMainWindow
):
    profile_options_changed = pyqtSignal()

    def __init__(self, config_manager: ConfigManager, i18n: I18nManager, *, app_info=None):
        super().__init__()

        self.config_manager = config_manager
        self.i18n = i18n
        user_config_dir = self.config_manager.config_dir

        loader = get_plugin_loader()
        try:
            loader.initialize(config_manager=self.config_manager, app_info=app_info)
        except Exception as e:
            logger.error(f"Plugin initialization failed: {e}")

        self._game_metadata_manager = GameMetadataManager()
        self._mod_metadata_manager = ModMetadataManager()

        self.mod_manager = ModManager(self.config_manager)
        self.mod_service = ModService(self.mod_manager)

        self._highlight_rule_manager = HighlightRuleManager()
        self._mod_filter_manager = ModFilterManager()

        self.user_config = init_user_config(user_config_dir, defaults=get_user_config_defaults)
        self.search_parser = StructuredSearchParser(self.user_config)

        theme_manager = get_theme_manager()

        self._manager_collection = ManagerCollection(
            config_manager=self.config_manager,
            mod_service=self.mod_service,
            game_metadata_manager=self._game_metadata_manager,
            mod_metadata_manager=self._mod_metadata_manager,
            highlight_rule_manager=self._highlight_rule_manager,
            mod_filter_manager=self._mod_filter_manager,
            i18n=self.i18n,
            theme_manager=theme_manager,
        )

        self._game_session = GameSession(loader, self._manager_collection, self.mod_service)
        self._game_session.activate_last_game()
        if self.game_adapter is None:
            logger.warning("No game plugin loaded, some features will be unavailable")
        else:
            DraggableListWidget.set_game_mime_type(self._game_session.token.game_id)

        self.current_profile: Optional[ModProfile] = None
        self.current_profile_name: str = ""
        self._profile_options_draft: dict | None = None
        self._selection_manager = ListSelectionManager()
        self._selection_just_changed: bool = False
        self._delegate_data_provider = DelegateDataProvider(self._highlight_rule_manager.get_highlight)
        self._scan_coordinator = ScanCoordinator(self)
        self._scan_coordinator.results_ready.connect(self._on_scan_finished)
        self._scan_coordinator.progress.connect(self._on_scan_progress)
        self._scan_coordinator.error.connect(self._on_scan_error)
        self._scan_coordinator.idle.connect(self._finish_pending_close)
        self._scan_coordinator.idle.connect(self._finish_pending_game_switch)
        self._plugin_analysis = PluginAnalysisSession(self._game_session, self.mod_service, tr, self)
        self._plugin_analysis.issues_changed.connect(self._refresh_mod_issues)
        self._plugin_analysis.reports_applied.connect(self._on_plugin_reports_applied)
        self._plugin_analysis.progress.connect(self._on_plugin_analysis_progress)
        self._plugin_analysis.idle.connect(self._finish_pending_close)
        self._plugin_analysis.idle.connect(self._finish_pending_game_switch)
        self._show_issue_results_when_ready = False
        self._pending_game_switch = None
        self._startup_update_worker = None
        self._startup_update_progress = None
        self._save_import_worker = None
        self._save_import_wait = None
        self._close_prepared = False

        self._dependency_debouncer = Debouncer(
            self._do_update_dependency_lines,
            config_key="dependency_update_delay"
        )
        self._validate_debouncer = Debouncer(
            self._do_auto_validate_load_order,
            config_key="validate_delay"
        )

        self._saved_enabled_order: tuple[str, ...] = ()
        self._scan_render_state = None
        self._scan_ui_state = None
        self._list_filter_runs = {}
        self._pending_plugin_list_refresh: tuple[SessionToken, bool, bool] | None = None
        self._plugin_list_timer = QTimer(self)
        self._plugin_list_timer.setSingleShot(True)
        self._plugin_list_timer.timeout.connect(self._refresh_pending_plugin_lists)

        self._init_ui()
        self._init_connections()
        self._plugin_panel_manager = PluginPanelManager(self, self._warn_feature_panel_compatibility)
        loader.bind_feature_ui(self._load_feature_plugin_ui, self._plugin_panel_manager.unload_feature_ui)
        loader.initialize_feature_plugins(self._manager_collection, user_config_dir)
        self._refresh_feature_plugins_menu()
        self._mod_filter_manager.filters_changed.connect(self._on_plugin_filters_changed)
        connect_plugin_events(self.mod_service.event_bus)
        self.mod_service.event_bus.subscribe(EventType.MODS_CHANGED, self._on_plugin_mods_changed)
        ToastManager.init(self)

        get_plugin_event_bus().subscribe(PluginEventType.MOD_HIGHLIGHT_RULES_CHANGED, self._invalidate_plugin_highlights)

        for failure in loader.take_installation_failures():
            show_installation_failure(self, failure)
        for package, reason in loader.take_removal_failures():
            show_plugin_removal_failure(self, package, reason, retry=True)
        self._load_settings()
        if update_service.get_update_service().get_version_check_url():
            QTimer.singleShot(500, self._check_startup_updates)

    @property
    def game_adapter(self):
        return self._game_session.adapter

    def _on_plugin_mods_changed(self, event: Event):
        if self._close_prepared or event.source != PLUGIN_MOD_COMMAND:
            return
        change = event.data["change"]
        enabled_changed = change.enabled_order_changed
        disabled_changed = change.disabled_order_changed
        if self._scan_render_state is not None:
            self._scan_render_state.order_changed = True
            return

        token = self._game_session.token
        pending = self._pending_plugin_list_refresh
        if pending is not None and pending[0] == token:
            enabled_changed = enabled_changed or pending[1]
            disabled_changed = disabled_changed or pending[2]
        self._pending_plugin_list_refresh = (token, enabled_changed, disabled_changed)
        # Plugin predicates can issue commands while the view is traversing its rows.
        if not self._plugin_list_timer.isActive():
            self._plugin_list_timer.start(0)

    def _refresh_pending_plugin_lists(self):
        if not self._close_prepared:
            self._refresh_mod_lists(False, False)

    def _take_pending_plugin_list_refresh(self) -> tuple[bool, bool]:
        pending, self._pending_plugin_list_refresh = self._pending_plugin_list_refresh, None
        if pending is not None:
            self._plugin_list_timer.stop()
            token, enabled, disabled = pending
            if token == self._game_session.token:
                return enabled, disabled
        return False, False

    def _load_feature_plugin_ui(self, plugin_id: str):
        loader = get_plugin_loader()
        plugin = loader.get_feature_plugin(plugin_id)
        if plugin is not None:
            info = loader.get_plugin_info(plugin_id)
            if info.installing and plugin.is_initialized():
                menu = QMenu(self)
                try:
                    for item in plugin.get_menu_items():
                        self._add_plugin_menu_item(menu, item, plugin_id, record_actions=False)
                finally:
                    menu.deleteLater()
            self._plugin_panel_manager.load_feature_ui(plugin_id, plugin, self._on_feature_plugin_menu_action,
                                                    strict=info.installing)

    def _warn_feature_panel_compatibility(self, plugin_id: str):
        if not self._close_prepared:
            loader = get_plugin_loader()
            warn_plugin_compatibility(self, loader, loader.get_plugin_info(plugin_id))

    def _init_ui(self):
        self._update_window_title()
        min_width = get_ui_constant('main_window', 'min_width', 1200)
        min_height = get_ui_constant('main_window', 'min_height', 700)
        self.setMinimumSize(min_width, min_height)
        self.base_font_size = self.config_manager.get_font_size()
        self._create_menu_bar()
        self._create_tool_bar()
        self._create_central_widget()
        self._refresh_game_pages()
        self._create_status_bar()
        self._update_save_import_action()

    def _create_central_widget(self):
        self._central_widget = QWidget()
        self.setCentralWidget(self._central_widget)

        main_layout = QVBoxLayout(self._central_widget)
        central_margin = get_ui_constant('main_window', 'central_margin', 5)
        main_layout.setContentsMargins(central_margin, central_margin, central_margin, central_margin)
        main_layout.setSpacing(get_ui_constant('main_window', 'central_spacing', 5))

        self._view_switcher = QStackedWidget()

        self._main_view = QWidget()
        main_view_layout = QVBoxLayout(self._main_view)
        main_view_layout.setContentsMargins(0, 0, 0, 0)
        main_view_layout.setSpacing(get_ui_constant('main_window', 'central_spacing', 5))

        profile_bar = self._create_profile_bar()
        main_view_layout.addWidget(profile_bar)

        content_splitter = QSplitter(Qt.Orientation.Horizontal)
        info_panel = self._create_info_panel()
        content_splitter.addWidget(info_panel)

        lists_splitter = QSplitter(Qt.Orientation.Horizontal)
        disabled_panel = self._create_mod_list_panel(ListType.DISABLED)
        lists_splitter.addWidget(disabled_panel)
        enabled_panel = self._create_mod_list_panel(ListType.ENABLED)
        lists_splitter.addWidget(enabled_panel)
        legend_panel = self._create_legend_panel()
        lists_splitter.addWidget(legend_panel)

        lists_splitter.setSizes(get_ui_constant('main_window', 'lists_splitter_sizes', [300, 500, 160]))
        lists_splitter.setStretchFactor(0, 1)
        lists_splitter.setStretchFactor(1, 1)
        lists_splitter.setStretchFactor(2, 0)
        content_splitter.addWidget(lists_splitter)

        content_splitter.setSizes(get_ui_constant('main_window', 'content_splitter_sizes', [400, 900]))
        content_splitter.setStretchFactor(0, 0)
        content_splitter.setStretchFactor(1, 1)
        main_view_layout.addWidget(content_splitter, 1)

        self._view_switcher.addWidget(self._main_view)

        self._mod_update_view = ModUpdateView(
            self.config_manager,
            self.mod_service,
            self.base_font_size
        )
        self._mod_update_view.idle.connect(self._finish_pending_close)
        self._view_switcher.addWidget(self._mod_update_view)

        self._view_switcher.setCurrentWidget(self._main_view)
        main_layout.addWidget(self._view_switcher, 1)

        self._loading_overlay = LoadingOverlay(self.base_font_size, self._central_widget)
        self._loading_overlay.hide()

    def _create_mod_list_panel(self, list_type: ListType) -> ListPanel:
        panel = ListPanel(list_type, self.base_font_size, data_provider=self._delegate_data_provider)
        widget = panel.get_list_widget()
        is_enabled = list_type == ListType.ENABLED
        widget.mods_dropped.connect(lambda mod_ids, before: self._on_mods_dropped(mod_ids, list_type, before))
        widget.itemSelectionChanged.connect(lambda: self._on_selection_changed(widget))
        widget.itemClicked.connect(self._on_item_clicked)
        widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        widget.customContextMenuRequested.connect(self._show_mod_context_menu)
        widget.clear_selection_requested.connect(self._clear_selection)

        def refresh_filter():
            if not self._close_prepared:
                self._update_filter_list(is_enabled=is_enabled)

        search_debouncer = Debouncer(refresh_filter, config_key="search_delay")
        panel.search_changed.connect(lambda _text: search_debouncer.trigger())
        panel.type_filter_changed.connect(refresh_filter)
        panel.filter_mode_changed.connect(refresh_filter)

        if is_enabled:
            self.enabled_panel, self.enabled_list, self.enabled_search = panel, widget, panel.search_input
            widget.itemDoubleClicked.connect(self._on_enabled_double_click)
            panel.move_up_clicked.connect(self._move_mod_up)
            panel.move_down_clicked.connect(self._move_mod_down)
            panel.disable_selected_clicked.connect(self._disable_selected_mods)
            panel.disable_all_clicked.connect(self._disable_all_mods)
            self.dependency_lines_widget = DependencyLinesWidget(widget.viewport())
            self.dependency_lines_widget.set_list_widget(widget)
            widget.set_dependency_widget(self.dependency_lines_widget)
            self.dependency_lines_widget.show()
        else:
            self.disabled_panel, self.disabled_list, self.disabled_search = panel, widget, panel.search_input
            widget.itemDoubleClicked.connect(self._on_disabled_double_click)
            panel.enable_selected_clicked.connect(self._enable_selected_mods)
            panel.enable_all_clicked.connect(self._enable_all_mods)
        return panel

    def _create_legend_panel(self) -> QWidget:
        self.legend_widget = DependencyLegendWidget(base_font_size=self.base_font_size)
        self.legend_widget.legend_clicked.connect(self._on_legend_clicked)
        self.legend_widget.toggle_lines_requested.connect(self._toggle_dependency_lines)
        self.enabled_list.highlight_changed.connect(self._on_highlight_changed)
        self.dependency_lines_widget.colors_updated.connect(self.legend_widget.set_colors)
        return self.legend_widget

    def _create_info_panel(self) -> QWidget:
        self.info_panel = InfoPanel(
            self.mod_manager,
            self.user_config,
            self.base_font_size,
            self.config_manager
        )
        self.info_panel.metadata_changed.connect(self._on_info_metadata_changed)
        self.info_panel.locate_mod_requested.connect(self._locate_mod)
        return self.info_panel

    def _add_page_details(self, page_id, page, signal):
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        panel = InfoPanel(self.mod_manager, self.user_config, self.base_font_size, self.config_manager, page_id=page_id)
        signal.connect(panel.set_item_details)
        for lists in page.findChildren(ToggleLists):
            panel.metadata_changed.connect(lists.refresh_item_metadata)
        splitter.addWidget(panel)
        splitter.addWidget(page)
        splitter.setSizes([320, 880])
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        return splitter

    def _refresh_info_panels(self):
        for panel in self._view_switcher.findChildren(InfoPanel):
            panel.refresh_theme()

    def _on_info_metadata_changed(self, mod_id: str, field: str):
        self._refresh_list_items({mod_id})
        if field == "custom_name":
            self._mod_update_view.refresh_mod_names({mod_id})
        elif field == "ignored_issues":
            self._update_list_statistics(is_enabled=self.mod_service.is_mod_enabled(mod_id))

    def _create_status_bar(self):
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage(tr("ready"))
        self._plugin_analysis_progress = QProgressBar(self.status_bar)
        self._plugin_analysis_progress.setFixedWidth(110)
        self._plugin_analysis_progress.setTextVisible(False)
        self._plugin_analysis_progress.setRange(0, 0)
        self.status_bar.addPermanentWidget(self._plugin_analysis_progress)
        self._plugin_analysis_progress.hide()
        self._plugin_analysis.busy_changed.connect(self._plugin_analysis_progress.setVisible)

    def _init_connections(self):
        theme_manager = get_theme_manager()
        theme_manager.theme_changed.connect(self._on_theme_changed)

    def _on_theme_changed(self):
        apply_theme(QApplication.instance(), self.base_font_size)
        self._refresh_info_panels()
        self._invalidate_plugin_highlights()
        self._update_dependency_lines()
        self._refresh_toolbar_button_styles()
        self.disabled_panel.refresh_styles()
        self.enabled_panel.refresh_styles()
        self.profile_bar.refresh_styles()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_loading_overlay') and self._loading_overlay.isVisible():
            self._loading_overlay.setGeometry(self._central_widget.rect())

    def _load_settings(self):
        if not self.game_adapter:
            QMessageBox.warning(
                self,
                tr("no_game_plugin_title"),
                tr("no_game_plugin_message")
            )
            return

        width, height = self.config_manager.get_window_size()
        self.resize(width, height)

        self._refresh_profile_combo()
        self._load_game_settings()

    def _check_startup_updates(self):
        if self._close_prepared or self._startup_update_worker is not None:
            return
        from ui.dialogs.update_dialog import ChangelogDialog

        service = update_service.get_update_service()

        if service.consume_update_marker() == "completed":
            changelog_dialog = ChangelogDialog(self, limit=1)
            changelog_dialog.setWindowTitle(tr("update_success_title"))
            try:
                changelog_dialog.exec()
            finally:
                changelog_dialog.deleteLater()

        if self._close_prepared or self.config_manager.is_update_check_disabled():
            return

        self._startup_update_progress = QProgressBar(self.status_bar)
        self._startup_update_progress.setRange(0, 0)
        self._startup_update_progress.setTextVisible(False)
        self._startup_update_progress.setFixedWidth(110)
        self._startup_update_progress.setToolTip(tr("update_checking"))
        self.status_bar.addPermanentWidget(self._startup_update_progress)
        self._startup_update_worker = BackgroundTaskWorker(
            lambda: service.check_for_updates(raise_on_error=True), self,
        )
        self._startup_update_worker.finished.connect(self._on_startup_update_worker_finished)
        self._startup_update_worker.start()

    def _on_startup_update_checked(self, has_update, update_info):
        if not has_update or not update_info or self._close_prepared:
            return
        from ui.dialogs.update_dialog import UpdateCheckDialog, UpdateNotificationDialog
        notice = UpdateNotificationDialog(update_info, self)
        try:
            accepted = notice.exec() == QDialog.DialogCode.Accepted
            disable_checks = notice.disable_checks_requested()
        finally:
            notice.deleteLater()
        if self._close_prepared:
            return
        if disable_checks and not self.config_manager.set_update_check_disabled(True):
            QMessageBox.warning(self, tr("error_title"), tr("error_save_settings"))
        if accepted and not self._close_prepared and update_info.can_download:
            dialog = UpdateCheckDialog(self, update_info=update_info)
            try:
                dialog.exec()
            finally:
                dialog.deleteLater()

    def _on_startup_update_worker_finished(self):
        worker = self._startup_update_worker
        self._startup_update_worker = None
        if worker is None:
            return
        worker.deleteLater()
        if self._startup_update_progress is not None:
            self.status_bar.removeWidget(self._startup_update_progress)
            self._startup_update_progress.deleteLater()
            self._startup_update_progress = None
        if self._close_prepared:
            self._finish_pending_close()
            return
        try:
            outcome = worker.result()
        except OSError as error:
            logger.warning("Startup update check failed: %s", error)
            return
        if outcome is not None:
            self._on_startup_update_checked(*outcome)

    def _select_game_dir_path(self):
        if self._close_prepared or self._pending_game_switch or self._save_import_wait is not None:
            return
        adapter = self.game_adapter
        if adapter is None:
            QMessageBox.information(self, tr("no_game_plugin_title"), tr("no_game_plugin_message"))
            return
        token = self._game_session.token
        current_paths = self.config_manager.get_game_paths()
        dialog = GameSettingsDialog(
            current_paths, self, game_adapter=adapter, config_manager=self.config_manager,
            manager_collection=self._manager_collection,
        )
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted or token != self._game_session.token:
                return
            new_paths = dialog.get_paths()
            settings = dialog.get_game_setting_updates()
        finally:
            dialog.deleteLater()
        if new_paths is None:
            return
        paths_changed = new_paths != current_paths
        if paths_changed:
            if not self._prompt_unsaved_changes_for_switch() or token != self._game_session.token:
                return
            if not self.mod_manager.save_metadata():
                QMessageBox.warning(self, tr("error_title"), tr("error_save_profile"))
                return
        if not self.config_manager.apply_game_settings(new_paths, settings):
            QMessageBox.warning(self, tr("error_title"), tr("error_save_profile"))
            return
        self._update_window_title()
        self._refresh_game_menu()
        self._update_game_info_label()
        if paths_changed:
            self._refresh_plugin_menu()
            self._refresh_game_pages()
            self._check_game_plugin_compatibility(new_paths)
            self._scan_mods(prompt_unsaved=False)

    def _save_game_setting_choices(self, settings: dict) -> bool:
        if self.config_manager.update_game_settings(settings):
            return True
        QMessageBox.warning(self, tr("error_title"), tr("error_save_profile"))
        return False

    def _scan_mods(self, prompt_unsaved: bool = True):
        if self._pending_game_switch or self._close_prepared or self._save_import_wait is not None:
            return
        token = self._game_session.token
        if prompt_unsaved and not self._prompt_unsaved_changes_for_switch():
            return
        if (token != self._game_session.token or self._pending_game_switch
                or self._close_prepared or self._save_import_wait is not None):
            return
        adapter = self.game_adapter
        paths = self.config_manager.get_game_paths()
        if adapter is None or not paths.game_dir_path:
            QMessageBox.warning(self, tr("error_title"), tr("msg_no_game_dir_path"))
            return
        if not self.mod_manager.save_metadata():
            QMessageBox.warning(self, tr("error_title"), tr("error_save_profile"))
            return
        self._invalidate_plugin_analysis()
        token = self._game_session.invalidate()
        self._cancel_scan_ui_processing()
        self._show_scan_loading()
        self.status_bar.showMessage(tr("refresh_mods"))
        get_plugin_loader().mark_current_scan("started")
        self._scan_coordinator.request_scan(adapter, paths, token, i18n=self.i18n)

    def _show_scan_loading(self):
        self._loading_overlay.setGeometry(self._central_widget.rect())
        self._loading_overlay.show_overlay(tr("scan_mods_loading"))
        self._loading_overlay.set_status(tr("scan_mods_scanning"))

    def _on_scan_progress(self, done: int, total: int):
        self._loading_overlay.set_progress(done, total)
        if total:
            self._loading_overlay.set_status(f"{tr('scan_mods_loading')} ({done}/{total})")

    def _hide_scan_loading(self):
        self._loading_overlay.hide_overlay()

    def _on_scan_error(self, token: SessionToken, error_msg: str):
        if token != self._game_session.token:
            return
        get_plugin_loader().mark_current_scan("failed", error_msg)
        lists = ((self.enabled_list, self.mod_service.enabled_mod_order),
                 (self.disabled_list, self.mod_service.disabled_mod_order))
        if self.mod_service.resolver is not None and any(
            widget.count() != len(order) or any(
                widget.item(row).mod is not self.mod_service.get_mod_by_id(mod_id)
                for row, mod_id in enumerate(order)
            )
            for widget, order in lists
        ):
            self._start_scan_list_render(self._finish_scan_ui)
        else:
            self._hide_scan_loading()
            if self.mod_service.resolver is not None:
                self._prepare_catalog_analysis()
        ToastManager.show(tr("plugin.error").format(error_msg=error_msg))
        logger.error("Scan error: %s", error_msg)

    def _on_scan_finished(self, token: SessionToken, result: ScanResult):
        application = self._game_session.prepare_scan(token, result)
        if application is None:
            return
        self._cancel_scan_ui_processing()
        self._scan_ui_state = application
        self._loading_overlay.set_progress(0, application.total)
        QTimer.singleShot(0, lambda: self._process_scan_metadata_batch(application))

    def _cancel_scan_ui_processing(self):
        self._scan_ui_state = None
        self._cancel_scan_list_render()

    def _process_scan_metadata_batch(self, application: ScanApplication):
        if self._scan_ui_state is not application:
            return

        try:
            if not self._game_session.advance_scan(application):
                return
            self._loading_overlay.set_progress(application.position, application.total)
            if application.position < application.total:
                QTimer.singleShot(0, lambda: self._process_scan_metadata_batch(application))
                return

            self._scan_ui_state = None
            change = self._game_session.commit_scan(application, self.current_profile)
            if change is not None:
                loader = get_plugin_loader()
                info = loader.get_current_plugin_info()
                on_complete = self._finish_scan_ui
                if info is not None and application.result.game_version:
                    previous = loader.get_version_mismatches(info)
                    loader.set_detected_game_version(info.plugin_id, application.result.game_version)
                    if any(mismatch[0] == "game" and mismatch not in previous
                           for mismatch in loader.get_version_mismatches(info)):
                        on_complete = partial(self._finish_scan_ui, warning_token=application.token)
                loader.mark_current_scan("ok")
                self._mark_saved(change.enabled_order)
                self._set_profile_options(None)
                self._start_scan_list_render(on_complete)
        except (Exception, SystemExit) as exc:
            logger.exception("Scan application failed")
            if application.token == self._game_session.token:
                self._cancel_scan_ui_processing()
                self._on_scan_error(application.token, str(exc))

    def _finish_scan_ui(self, *, warning_token: SessionToken | None = None):
        self._prepare_catalog_analysis()
        self._update_status()
        self._update_game_info_label()
        self._update_dependency_lines()
        self._hide_scan_loading()
        if warning_token == self._game_session.token and not self._close_prepared:
            loader = get_plugin_loader()
            warn_plugin_compatibility(self, loader, loader.get_current_plugin_info())

    def _prepare_catalog_analysis(self):
        game_metadata = self._game_metadata_manager.get_metadata()
        version = game_metadata.game_version if game_metadata else ""
        self._plugin_analysis.set_catalog(version or self.mod_manager.game_version)
        self._auto_validate_load_order()

    def _invalidate_plugin_analysis(self):
        self._show_issue_results_when_ready = False
        self._plugin_analysis.invalidate()

    def _schedule_plugin_analysis(self) -> bool:
        return self._plugin_analysis.request_analysis(self._game_session.active_plugins())

    def _on_plugin_analysis_progress(self, done: int, total: int):
        self._plugin_analysis_progress.setRange(0, total)
        self._plugin_analysis_progress.setValue(done)

    def _on_plugin_reports_applied(self, failures):
        if failures:
            logger.warning("Plugin analysis failed: %s", failures)
            self.status_bar.showMessage(tr("plugin.analysis_failed"), 5000)
        if self._show_issue_results_when_ready:
            self._show_issue_results_when_ready = False
            self._show_issues_dialog()

    def closeEvent(self, event):
        if not self._close_prepared:
            if not self._prepare_close():
                event.ignore()
                return
            self._close_prepared = True
            self._game_session.invalidate()
            self.mod_service.event_bus.unsubscribe(EventType.MODS_CHANGED, self._on_plugin_mods_changed)
            get_plugin_event_bus().unsubscribe(PluginEventType.MOD_HIGHLIGHT_RULES_CHANGED,
                                               self._invalidate_plugin_highlights)
        self._cancel_scan_ui_processing()
        self._list_filter_runs.clear()
        self._scan_coordinator.shutdown()
        self._plugin_analysis.shutdown()
        self._mod_update_view.cleanup()
        if self._startup_update_worker is not None:
            self._startup_update_worker.cancel()
        self._cancel_save_import()
        if (not self._scan_coordinator.is_idle or not self._plugin_analysis.is_idle
                or not self._mod_update_view.is_idle
                or self._startup_update_worker is not None or self._save_import_worker is not None):
            event.ignore()
            return
        get_plugin_loader().shutdown_feature_plugins()
        QMainWindow.closeEvent(self, event)

    def _finish_pending_close(self):
        if (self._close_prepared and self._scan_coordinator.is_idle and self._plugin_analysis.is_idle
                and self._mod_update_view.is_idle and self._startup_update_worker is None
                and self._save_import_worker is None):
            QTimer.singleShot(0, self.close)

    def _finish_pending_game_switch(self):
        if self._close_prepared:
            return
        if (not self._scan_coordinator.is_idle or not self._plugin_analysis.is_idle
                or self._save_import_worker is not None):
            return
        if not self._pending_game_switch:
            if self._scan_ui_state is None and self._scan_render_state is None:
                self._hide_scan_loading()
            return
        plugin_id = self._pending_game_switch
        self._pending_game_switch = None
        self._hide_scan_loading()
        self._apply_game_switch(plugin_id)
