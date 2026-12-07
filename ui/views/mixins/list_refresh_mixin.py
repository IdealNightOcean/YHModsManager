import os
import time
import logging
from collections.abc import Iterable
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass, field
from typing import Callable, NamedTuple

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QAbstractItemView, QLineEdit, QListWidget

from yh_mods_manager_sdk import ListType, Mod, SearchField
from ui.draggable_list import DraggableListWidget
from ui.i18n import tr
from ui.widgets.list_panel import ListPanel
from ui.widgets.mod_list_item import ModListItem

logger = logging.getLogger(__name__)
_MIN_BATCH_FILTER_ROWS = 4_000
_FILTER_TIME_SLICE = 0.012


class ListContext(NamedTuple):
    list_widget: DraggableListWidget
    panel: ListPanel
    search: QLineEdit


@dataclass
class ScanListRender:
    rows: list[tuple[bool, Mod]]
    contexts: dict[bool, ListContext]
    filters: dict[bool, tuple]
    on_complete: Callable[[], None]
    batch: ExitStack
    position: int = 0
    order_changed: bool = False


@dataclass
class _ListFilterRun:
    context: ListContext
    filters: tuple
    position: int = 0
    changes: list[tuple[ModListItem, bool, bool]] = field(default_factory=list)


class ListRefreshMixin:
    _list_filter_runs: dict[bool, _ListFilterRun]

    def _cancel_scan_list_render(self):
        state, self._scan_render_state = self._scan_render_state, None
        if state is not None:
            state.batch.close()

    def _start_scan_list_render(self, on_complete):
        self._cancel_scan_list_render()
        self._list_filter_runs.clear()
        contexts = {is_enabled: self._get_list_context(is_enabled) for is_enabled in (True, False)}
        rows = [(True, mod) for mod in self.mod_service.get_enabled_mods()]
        rows.extend((False, mod) for mod in self.mod_service.get_disabled_mods())
        filters = {is_enabled: self._read_list_filter(ctx) for is_enabled, ctx in contexts.items()}
        with self._batch_update_context(*(ctx.list_widget for ctx in contexts.values())) as batch:
            for ctx in contexts.values():
                ctx.list_widget.clear()
            self._loading_overlay.set_progress(0, len(rows))
            state = ScanListRender(rows, contexts, filters, on_complete, batch.pop_all())
            self._scan_render_state = state
        self._clear_selection()
        QTimer.singleShot(0, lambda: self._render_scan_list_batch(state))

    def _render_scan_list_batch(self, state: ScanListRender):
        if state is not self._scan_render_state:
            return
        deadline = time.monotonic() + 0.012
        total = len(state.rows)
        end = min(state.position + 40, total)
        try:
            while not state.order_changed and state.position < end and time.monotonic() < deadline:
                is_enabled, mod = state.rows[state.position]
                ctx = state.contexts[is_enabled]
                item = ModListItem(mod)
                ctx.list_widget.addItem(item)
                self._apply_item_filter(item, *state.filters[is_enabled])
                if state is not self._scan_render_state:
                    return
                state.position += 1
            if state.order_changed:
                self._start_scan_list_render(state.on_complete)
                return
            self._loading_overlay.set_progress(state.position, total)
            if state.position < total:
                QTimer.singleShot(0, lambda: self._render_scan_list_batch(state))
                return
            self._update_all_list_statistics()
            self._cancel_scan_list_render()
            state.on_complete()
        except Exception as exc:
            logger.error("Mod list rendering failed: %s", exc, exc_info=True)
            self._cancel_scan_list_render()
            self._hide_scan_loading()
            self.status_bar.showMessage(str(exc))

    @contextmanager
    def _batch_update_context(self, *widgets: QListWidget):
        with ExitStack() as batch:
            for widget in widgets:
                batch.callback(self._restore_list_widget, widget, widget.signalsBlocked(), widget.updatesEnabled())
                widget.blockSignals(True)
                widget.setUpdatesEnabled(False)
            yield batch

    @staticmethod
    def _restore_list_widget(widget, signals_blocked, updates_enabled):
        widget.blockSignals(signals_blocked)
        widget.setUpdatesEnabled(updates_enabled)

    def _get_list_context(self, is_enabled: bool) -> ListContext:
        if is_enabled:
            return ListContext(self.enabled_list, self.enabled_panel, self.enabled_search)
        return ListContext(self.disabled_list, self.disabled_panel, self.disabled_search)

    def _read_list_filter(self, ctx: ListContext) -> tuple:
        return (self.search_parser.parse(ctx.search.text()), ctx.panel.get_type_filter_value(),
                ctx.panel.is_filter_only_mode())

    def _update_list_statistics(self, is_enabled: bool, items: Iterable[ModListItem] | None = None):
        ctx = self._get_list_context(is_enabled)
        if items is None:
            items = (ctx.list_widget.item(row) for row in range(ctx.list_widget.count()))
        visible_count = 0
        issue_count = 0
        for item in items:
            if item.isHidden():
                continue
            visible_count += 1
            has_issue = item.mod.has_any_visible_issue if is_enabled else item.mod.has_visible_static_issue
            if has_issue():
                issue_count += 1
        ctx.panel.set_count(visible_count, issue_count)

    def _update_all_list_statistics(self):
        self._update_list_statistics(is_enabled=True)
        self._update_list_statistics(is_enabled=False)

    def _update_filter_list(self, is_enabled: bool, *, filters=None):
        ctx = self._get_list_context(is_enabled)
        if filters is None:
            filters = self._read_list_filter(ctx)
        run = _ListFilterRun(ctx, filters)
        self._list_filter_runs[is_enabled] = run
        if self._scan_render_state is not None:
            self._scan_render_state.filters[is_enabled] = filters
        elif ctx.list_widget.count() >= _MIN_BATCH_FILTER_ROWS:
            QTimer.singleShot(0, lambda: self._evaluate_filter_batch(is_enabled, run))
            return
        self._evaluate_filter_batch(is_enabled, run, batched=False)

    def _evaluate_filter_batch(self, is_enabled: bool, run: _ListFilterRun, *, batched: bool = True):
        if self._list_filter_runs.get(is_enabled) is not run:
            return
        widget = run.context.list_widget
        deadline = time.monotonic() + _FILTER_TIME_SLICE if batched else None
        total = widget.count()
        while run.position < total:
            item = widget.item(run.position)
            hidden, masked = self._item_filter_state(item, *run.filters)
            if self._list_filter_runs.get(is_enabled) is not run:
                return
            if hidden != item.isHidden() or masked != item.is_masked:
                run.changes.append((item, hidden, masked))
            run.position += 1
            if deadline is not None and time.monotonic() >= deadline:
                break
        if run.position < total:
            QTimer.singleShot(0, lambda: self._evaluate_filter_batch(is_enabled, run))
            return

        del self._list_filter_runs[is_enabled]
        # Commit visibility and selection together after all predicates have run.
        with self._batch_update_context(widget):
            for item, hidden, masked in run.changes:
                self._set_item_filter_state(item, hidden, masked)
        self._finish_filter_update(is_enabled, widget)

    def _finish_filter_update(self, is_enabled: bool, widget: DraggableListWidget):
        self._update_list_statistics(is_enabled)
        self._deselect_hidden_mods(widget)
        if is_enabled and self._scan_render_state is None:
            self.dependency_lines_widget.invalidate_visibility()

    def _deselect_hidden_mods(self, widget: DraggableListWidget):
        selected = widget.selectedItems()
        visible = [item for item in selected if not item.isHidden()]
        if len(visible) == len(selected):
            return
        if self._selection_manager.get_active_list() == widget.list_type:
            self._restore_mod_selection(widget, (item.mod.id for item in visible))
        else:
            widget.replace_selected_rows(sorted(widget.row(item) for item in visible))

    def _apply_item_filter(self, item, parsed, type_filter, filter_only_mode) -> bool:
        return self._set_item_filter_state(item, *self._item_filter_state(item, parsed, type_filter, filter_only_mode))

    def _item_filter_state(self, item, parsed, type_filter, filter_only_mode) -> tuple[bool, bool]:
        mod = item.mod
        matches = (self.search_parser.matches(mod, parsed) and (not type_filter or mod.mod_type == type_filter)
                   and self._mod_filter_manager.matches_active_filters(mod))
        return filter_only_mode and not matches, not filter_only_mode and not matches

    @staticmethod
    def _set_item_filter_state(item, hidden: bool, masked: bool) -> bool:
        item.is_masked = masked
        if hidden == item.isHidden():
            return False
        item.setHidden(hidden)
        return True

    def _update_issue_sensitive_lists(self):
        filters_enabled = self._mod_filter_manager.has_active_filters()
        for is_enabled in (True, False):
            filters = self._read_list_filter(self._get_list_context(is_enabled))
            if filters_enabled or SearchField.ISSUE in filters[0]["filters"]:
                self._update_filter_list(is_enabled, filters=filters)
            else:
                self._update_list_statistics(is_enabled)

    def _on_plugin_filters_changed(self):
        if not self._close_prepared:
            self._update_filter_list(is_enabled=True)
            self._update_filter_list(is_enabled=False)

    def _refresh_mod_lists(
        self, enabled: bool, disabled: bool, *,
        selection: tuple[ListType, Iterable[str]] | None = None,
        clear_selection: bool = False, catalog_changed: bool = False,
    ):
        pending_enabled, pending_disabled = self._take_pending_plugin_list_refresh()
        enabled = enabled or pending_enabled
        disabled = disabled or pending_disabled
        if not (enabled or disabled):
            return
        if self._scan_render_state is not None:
            self._scan_render_state.order_changed = True
            return
        active = self._selection_manager.get_active_list()
        active_refreshed = enabled if active == ListType.ENABLED else disabled
        if selection is None and active is not None and (active_refreshed or clear_selection):
            selection = (active, () if clear_selection else self._selection_manager.get_selected_ids())
        if enabled:
            self._refresh_list(is_enabled=True)
        if disabled:
            self._refresh_list(is_enabled=False)
        self._update_status()
        if enabled or catalog_changed:
            self._auto_validate_load_order()
            self._update_dependency_lines()
        if selection is not None:
            target, mod_ids = selection
            self._restore_mod_selection(self._get_list_context(target == ListType.ENABLED).list_widget, mod_ids)

    def _refresh_list(self, is_enabled: bool):
        """Project the current order onto reusable list rows."""
        self._list_filter_runs.pop(is_enabled, None)
        ctx = self._get_list_context(is_enabled)
        widget = ctx.list_widget
        mods = self.mod_service.get_enabled_mods() if is_enabled else self.mod_service.get_disabled_mods()
        top = widget.itemAt(widget.viewport().width() // 2, 0)
        top_id = top.mod.id if top is not None else None
        scroll_bar = widget.verticalScrollBar()
        scroll_value = scroll_bar.value()
        with self._batch_update_context(widget):
            rows = widget.set_mod_order(mods)

            parsed, type_filter, filter_only_mode = self._read_list_filter(ctx)
            has_filters = (parsed["text"] or parsed["filters"] or type_filter
                           or self._mod_filter_manager.has_active_filters())
            visibility_changed = False
            for _, item in rows.values():
                if has_filters or item.is_masked or item.isHidden():
                    visibility_changed |= self._apply_item_filter(item, parsed, type_filter, filter_only_mode)
            if top_id is not None:
                anchor = rows.get(top_id)
                if anchor is None or anchor[1].isHidden():
                    widget.doItemsLayout()
                    scroll_bar.setValue(scroll_value)
                elif anchor[1] is not top or visibility_changed:
                    widget.scrollToItem(anchor[1], QAbstractItemView.ScrollHint.PositionAtTop)
            self._update_list_statistics(is_enabled, (item for _, item in rows.values()))
        if is_enabled:
            self.dependency_lines_widget.invalidate_visibility()

    def _update_status(self):
        total = self.mod_manager.mod_count
        enabled = self.mod_manager.enabled_count
        profile = self.current_profile_name if self.current_profile_name else tr("none")
        game_dir_path = self.config_manager.get_game_dir_path()
        path_info = f" | {tr('game_dir_path_set')}: {os.path.basename(game_dir_path)}" if game_dir_path else ""
        self.status_bar.showMessage(tr("status_format").format(total, enabled, profile, path_info))

    def _refresh_list_items(self, mod_ids: set[str]):
        if not mod_ids:
            return
        for is_enabled in (True, False):
            ctx = self._get_list_context(is_enabled)
            widget = ctx.list_widget
            items = [item for mod_id in mod_ids if (item := widget.find_mod_item(mod_id)) is not None]
            if not items:
                continue
            filters = self._read_list_filter(ctx)
            if is_enabled in self._list_filter_runs:
                self._update_filter_list(is_enabled, filters=filters)
                continue
            visibility_changed = False
            with self._batch_update_context(widget):
                for item in items:
                    visibility_changed |= self._apply_item_filter(item, *filters)
            if visibility_changed:
                self._finish_filter_update(is_enabled, widget)
        self._invalidate_plugin_highlights()

    def _clear_mod_lists(self):
        self._cancel_scan_ui_processing()
        self._list_filter_runs.clear()
        with self._batch_update_context(self.enabled_list, self.disabled_list):
            self.enabled_list.clear()
            self.disabled_list.clear()
        self.dependency_lines_widget.update_dependencies({})
        self._update_all_list_statistics()
        self._mark_saved()
        self._clear_selection()
