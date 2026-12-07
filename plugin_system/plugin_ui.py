import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDockWidget, QMainWindow, QToolBar, QWidget

if TYPE_CHECKING:
    from yh_mods_manager_sdk import FeaturePlugin

logger = logging.getLogger(__name__)


class PluginPanelManager:
    """管理功能插件挂载在主窗口中的面板和工具栏。"""

    PANEL_POSITIONS = {
        "left": Qt.DockWidgetArea.LeftDockWidgetArea,
        "right": Qt.DockWidgetArea.RightDockWidgetArea,
        "bottom": Qt.DockWidgetArea.BottomDockWidgetArea,
    }

    def __init__(self, main_window: QMainWindow, on_panel_shown: Callable[[str], None] | None = None):
        self._main_window = main_window
        self._on_panel_shown = on_panel_shown
        self._panels: dict[str, dict[str, QDockWidget]] = {}
        self._toolbars: dict[str, QToolBar] = {}

    def get_panel(self, plugin_id: str, panel_id: str) -> QWidget | None:
        dock = self._panels.get(plugin_id, {}).get(panel_id)
        return dock.widget() if dock is not None else None

    def _load_panels(self, plugin_id: str, plugin: "FeaturePlugin", strict: bool) -> None:
        panels = self._panels.setdefault(plugin_id, {})
        for config in plugin.get_panels():
            panel_id = config.get("id")
            factory = config.get("widget_factory")
            dock = None
            try:
                if not panel_id or not callable(factory):
                    raise ValueError("Plugin panel must define an id and widget_factory")
                if panel_id in panels:
                    raise ValueError(f"Duplicate plugin panel: {panel_id}")
                widget = factory()
                if not isinstance(widget, QWidget):
                    raise TypeError("Plugin panel factory must return a QWidget")
                dock = QDockWidget(config.get("title", panel_id), self._main_window)
                dock.setWidget(widget)
                dock.setObjectName(f"{plugin_id}_{panel_id}")
                dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable |
                                 QDockWidget.DockWidgetFeature.DockWidgetClosable)
                area = self.PANEL_POSITIONS.get(config.get("position"), Qt.DockWidgetArea.RightDockWidgetArea)
                self._main_window.addDockWidget(area, dock)
                if not config.get("visible", True):
                    dock.hide()
                if self._on_panel_shown is not None:
                    dock.visibilityChanged.connect(
                        lambda shown, panel=panel_id, current=dock: self._panel_visibility_changed(
                            plugin_id, panel, current, shown
                        ),
                        Qt.ConnectionType.QueuedConnection,
                    )
                panels[panel_id] = dock
            except Exception:
                if dock is not None:
                    self._main_window.removeDockWidget(dock)
                    dock.deleteLater()
                if strict:
                    raise
                logger.exception("Failed to mount panel %s for plugin %s", panel_id, plugin_id)

    def _panel_visibility_changed(self, plugin_id: str, panel_id: str, dock: QDockWidget, shown: bool):
        if shown and self._panels.get(plugin_id, {}).get(panel_id) is dock:
            self._on_panel_shown(plugin_id)

    def load_feature_ui(self, plugin_id: str, plugin: "FeaturePlugin", on_action: Callable[[str, str], None], *,
                        strict: bool = False) -> None:
        self.unload_feature_ui(plugin_id)
        try:
            self._load_panels(plugin_id, plugin, strict)
            items = plugin.get_toolbar_items()
            if not items:
                return
            toolbar = QToolBar(plugin.get_plugin_name(), self._main_window)
            self._toolbars[plugin_id] = toolbar
            for item in items:
                action_id = item.get("action_id")
                label = item.get("label")
                if not action_id or not label:
                    if strict:
                        raise ValueError("Plugin toolbar item must define an action_id and label")
                    continue
                action = toolbar.addAction(label)
                action.setEnabled(item.get("enabled", True))
                action.setToolTip(item.get("tooltip", label))
                action.triggered.connect(lambda checked=False, identifier=action_id: on_action(plugin_id, identifier))
            if toolbar.actions():
                self._main_window.addToolBar(toolbar)
            else:
                toolbar.deleteLater()
                del self._toolbars[plugin_id]
        except (Exception, SystemExit):
            self.unload_feature_ui(plugin_id)
            raise

    def unload_feature_ui(self, plugin_id: str) -> None:
        for dock in self._panels.pop(plugin_id, {}).values():
            self._main_window.removeDockWidget(dock)
            dock.deleteLater()
        toolbar = self._toolbars.pop(plugin_id, None)
        if toolbar is not None:
            for action in toolbar.actions():
                action.setEnabled(False)
                action.triggered.disconnect()
            self._main_window.removeToolBar(toolbar)
            toolbar.deleteLater()
