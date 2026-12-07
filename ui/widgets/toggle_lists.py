from PyQt6.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt6.QtWidgets import QListWidgetItem, QSplitter

from yh_mods_manager_sdk import ListType, ToggleListEntry
from ui.draggable_list import TRANSFER_GROUP_ROLE
from ui.styles import FontSize, get_calculated_font_size
from .list_panel import ListPanel
from .mod_list_item import ToggleListItem


class ToggleLists(QSplitter):
    """Two standard list panels for enabling fixed-order content."""

    toggle_requested = pyqtSignal(list, bool)
    selection_changed = pyqtSignal(str)

    def __init__(self, disabled_title: str, enabled_title: str, base_font_size: int, *, get_metadata=None):
        super().__init__(Qt.Orientation.Horizontal)
        self.setChildrenCollapsible(False)
        self._get_metadata = get_metadata
        self._rows = {}
        self.disabled_panel = ListPanel(ListType.DISABLED, base_font_size, toggle_only=True, title=disabled_title)
        self.enabled_panel = ListPanel(ListType.ENABLED, base_font_size, toggle_only=True, title=enabled_title)
        self.disabled_list = self.disabled_panel.get_list_widget()
        self.enabled_list = self.enabled_panel.get_list_widget()
        self.disabled_list.set_transfer_peer(self.enabled_list)
        self.enabled_list.set_transfer_peer(self.disabled_list)
        self.addWidget(self.disabled_panel)
        self.addWidget(self.enabled_panel)
        self.setStretchFactor(0, 1)
        self.setStretchFactor(1, 1)

        self.disabled_panel.enable_selected_clicked.connect(lambda: self._toggle_selection(self.disabled_list, True))
        self.enabled_panel.disable_selected_clicked.connect(lambda: self._toggle_selection(self.enabled_list, False))
        self.disabled_list.itemSelectionChanged.connect(lambda: self._select(self.disabled_list, self.enabled_list))
        self.enabled_list.itemSelectionChanged.connect(lambda: self._select(self.enabled_list, self.disabled_list))
        self.disabled_list.itemDoubleClicked.connect(lambda item: self._toggle_item(item, True))
        self.enabled_list.itemDoubleClicked.connect(lambda item: self._toggle_item(item, False))
        self.disabled_list.mods_dropped.connect(lambda ids, before: self.toggle_requested.emit(ids, False))
        self.enabled_list.mods_dropped.connect(lambda ids, before: self.toggle_requested.emit(ids, True))
        self._update_buttons()

    @staticmethod
    def _selected_ids(widget) -> list[str]:
        return [item.entry.id for item in widget.selectedItems() if isinstance(item, ToggleListItem) and item.entry.can_toggle]

    def _update_buttons(self):
        self.disabled_panel.enable_btn.setEnabled(bool(self._selected_ids(self.disabled_list)))
        self.enabled_panel.disable_btn.setEnabled(bool(self._selected_ids(self.enabled_list)))

    def _select(self, widget, other):
        selected = widget.selectedItems()
        if selected:
            current = widget.currentItem()
            item = current if current in selected else selected[0]
            with QSignalBlocker(other):
                other.clearSelection()
            self.selection_changed.emit(item.entry.id)
        self._update_buttons()

    def _toggle_selection(self, widget, enabled: bool):
        if ids := self._selected_ids(widget):
            self.toggle_requested.emit(ids, enabled)

    def _toggle_item(self, item, enabled: bool):
        if isinstance(item, ToggleListItem) and item.entry.can_toggle:
            self.toggle_requested.emit([item.entry.id], enabled)

    def refresh_item_metadata(self, item_id: str):
        if item := self._rows.get(item_id):
            item.update_display(self._get_metadata(item_id) if self._get_metadata else None)

    def set_entries(self, disabled: list[tuple[str, list[ToggleListEntry]]],
                    enabled: list[tuple[str, list[ToggleListEntry]]], selected_id: str | None = None):
        """Render both lists in order, using group titles to match their sections."""
        self._rows.clear()
        selection = None
        for panel, groups in ((self.disabled_panel, disabled), (self.enabled_panel, enabled)):
            widget = panel.get_list_widget()
            count = 0
            with QSignalBlocker(widget):
                widget.clear()
                for title, entries in groups:
                    header = QListWidgetItem(title, widget)
                    header.setData(TRANSFER_GROUP_ROLE, title)
                    header.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    font = widget.font()
                    font.setBold(True)
                    font.setPointSize(get_calculated_font_size(panel.base_font_size, FontSize.SMALL))
                    header.setFont(font)
                    for entry in entries:
                        item = ToggleListItem(entry, widget)
                        item.setData(TRANSFER_GROUP_ROLE, title)
                        self._rows[entry.id] = item
                        self.refresh_item_metadata(entry.id)
                        if entry.id == selected_id:
                            selection = widget, item
                    count += len(entries)
            panel.set_count(count)
        if selection is not None:
            widget, item = selection
            widget.setCurrentItem(item)
        self._update_buttons()
