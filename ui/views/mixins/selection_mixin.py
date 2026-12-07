from yh_mods_manager_sdk import get_event_bus, ListType, PluginEventType
from ui.i18n import tr
from ui.toast_widget import ToastManager


class SelectionMixin:
    _selection_just_changed: bool

    def _on_item_clicked(self, item):
        if not item:
            return
        sender_list = self.sender()
        if self._selection_just_changed:
            self._selection_just_changed = False
            return
        if self._selection_manager.is_selected(item.mod.id) and item.isSelected():
            blocked = sender_list.blockSignals(True)
            sender_list.clearSelection()
            sender_list.blockSignals(blocked)
            self._clear_selection()

    def _on_selection_changed(self, source_list, *, user_input: bool = True):
        self._selection_just_changed = user_input
        list_type = ListType.ENABLED if source_list == self.enabled_list else ListType.DISABLED
        ids = [item.mod.id for item in source_list.selectedItems()]
        current = source_list.currentItem()
        if not user_input and current is not None and current.isSelected():
            ids.remove(current.mod.id)
            ids.append(current.mod.id)
        previous = self._selection_manager
        changed = (set(ids) != previous.get_selected_ids()
                   or (ids[-1] if ids else None) != previous.get_primary_selection()
                   or (list_type if ids else None) != previous.get_active_list())
        if not self._selection_manager.can_select_in_list(list_type):
            other_list = self.disabled_list if source_list == self.enabled_list else self.enabled_list
            blocked = other_list.blockSignals(True)
            other_list.clearSelection()
            other_list.blockSignals(blocked)
        previous.set_selection(ids, list_type)
        self._update_selection_ui(publish=changed)

    def _update_selection_ui(self, *, publish=True):
        primary_id = self._selection_manager.get_primary_selection()
        self.info_panel.set_current_mod(self.mod_service.get_mod_by_id(primary_id) if primary_id else None)
        self._delegate_data_provider.update(self._selection_manager, self.mod_manager)
        self.enabled_list.viewport().update()
        self.disabled_list.viewport().update()
        dep_widget = self.enabled_list.get_dependency_widget()
        if dep_widget:
            dep_widget.set_highlight_mod(primary_id, is_selected=True)
        self.legend_widget.set_highlight_mod(primary_id, is_selected=True)
        self._update_focused_dependency_lines()

        if not publish:
            return
        get_event_bus().publish(
            PluginEventType.MOD_SELECTION_CHANGED,
            {
                "selected_ids": self._selection_manager.get_selected_ids(),
                "primary_id": primary_id,
                "list_type": self._selection_manager.get_active_list(),
                "is_multi": self._selection_manager.is_multi_select()
            }
        )

    def _restore_mod_selection(self, widget, mod_ids):
        mod_ids = set(mod_ids)
        positions = widget.mod_rows() if mod_ids else {}
        rows = {
            mod_id: row[0] for mod_id in mod_ids
            if (row := positions.get(mod_id)) is not None and not row[1].isHidden()
        }
        selection = self._selection_manager
        primary = selection.get_primary_selection() if selection.get_active_list() == widget.list_type else None
        widget.replace_selected_rows(sorted(rows.values()), current_row=rows.get(primary))
        self._on_selection_changed(widget, user_input=False)

    def _invalidate_plugin_highlights(self, _event=None):
        self._delegate_data_provider.invalidate_plugin_highlights()
        self.enabled_list.viewport().update()
        self.disabled_list.viewport().update()

    def _clear_selection(self):
        changed = self._selection_manager.get_active_list() is not None
        self._selection_manager.clear_selection()
        self._selection_just_changed = False
        self._update_selection_ui(publish=changed)

    def _locate_mod(self, mod_id: str):
        if not mod_id:
            return
        for list_widget in (self.enabled_list, self.disabled_list):
            item = list_widget.find_mod_item(mod_id)
            if item is None:
                continue
            if item.isHidden():
                ToastManager.show(tr("mod_hidden_by_filter"))
                return
            with self._batch_update_context(self.enabled_list, self.disabled_list):
                self.enabled_list.clearSelection()
                self.disabled_list.clearSelection()
                list_widget.setCurrentItem(item)
                list_widget.scrollToItem(item)
            self._selection_manager.set_selection([mod_id], list_widget.list_type)
            self._selection_just_changed = False
            self._update_selection_ui()
            return
