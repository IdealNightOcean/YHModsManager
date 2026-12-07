from typing import Optional

from ui.i18n import tr


_MAX_OVERVIEW_EDGES = 20_000


class DependencyMixin:
    _dependency_lines_focused = False

    def _update_dependency_lines(self):
        self._dependency_debouncer.trigger()

    def _do_update_dependency_lines(self):
        enabled = self.mod_service.get_enabled_mods()
        self.legend_widget.set_mod_names({mod.id: mod.display_name for mod in enabled})
        resolver = self.mod_service.resolver
        enabled_ids = {mod.id for mod in enabled}
        dependencies = {}
        edge_count = 0
        self._dependency_lines_focused = False
        if resolver:
            for mod_id, matches in resolver.iter_required_dependencies((mod.id for mod in enabled), enabled_ids):
                if matches:
                    edge_count += len(matches)
                    if edge_count > _MAX_OVERVIEW_EDGES:
                        self._dependency_lines_focused = True
                        break
                    dependencies[mod_id] = matches
        tooltip = tr("dependency_legend_select_mod") if self._dependency_lines_focused else ""
        self.legend_widget.setToolTip(tooltip)
        if self._dependency_lines_focused:
            self._update_focused_dependency_lines()
        else:
            self.dependency_lines_widget.update_dependencies(dependencies)

    def _update_focused_dependency_lines(self):
        if not self._dependency_lines_focused:
            return
        selected = self._selection_manager.get_primary_selection()
        resolver = self.mod_service.resolver
        dependencies = {}
        if resolver is not None and selected is not None and self.mod_service.is_mod_enabled(selected):
            enabled_order = self.mod_service.enabled_mod_order
            dependents = resolver.get_required_dependents((selected,))
            dependencies = {mod_id: [selected] for mod_id in enabled_order if mod_id in dependents}
            targets = resolver.get_required_dependencies(selected, set(enabled_order))
            if targets:
                dependencies[selected] = targets
        self.dependency_lines_widget.update_dependencies(dependencies)

    def _on_legend_clicked(self, mod_id: str):
        self._locate_mod(mod_id)

    def _toggle_dependency_lines(self):
        self.dependency_lines_widget.toggle_lines()
        self.legend_widget.set_show_lines(self.dependency_lines_widget.is_showing_lines())
        self.enabled_list.viewport().update()

    def _on_highlight_changed(self, mod_id: Optional[str]):
        self.legend_widget.set_highlight_mod(mod_id, is_selected=False)
