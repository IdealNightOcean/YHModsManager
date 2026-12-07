from __future__ import annotations

from dataclasses import dataclass, replace
from typing import List, TYPE_CHECKING

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QMessageBox

from core.dependency_resolver import DependencyCycleError
from core.game_session import SessionToken
from ui.dialogs.dependency_choices_dialog import review_dependency_choices
from ui.dialogs.profile_change_dialog import ProfileConflictModel, show_profile_changes
from ui.dialogs.validation_result_dialog import ValidationIssue, ValidationResultDialog
from yh_mods_manager_sdk import ListType, Mod, ModIssueStatus
from yh_mods_manager_sdk.enum_extension import EnumExtension, get_issue_extension
from ui.i18n import tr

if TYPE_CHECKING:
    from .profile_mixin import ProfilePreviewState

_DISABLE_PREVIEW_LIMIT = 8


@dataclass(frozen=True, slots=True)
class _SortUndo:
    session_token: SessionToken
    profile_name: str
    previous_order: list[str]
    sorted_order: list[str]


class ModOperationsMixin:
    _last_sort: _SortUndo | None = None

    @staticmethod
    def _selected_mod_ids(list_widget) -> List[str]:
        return [item.mod.id for item in list_widget.selected_items_in_order()]

    def _enable_selected_mods(self):
        self._enable_mods(self._selected_mod_ids(self.disabled_list))

    def _on_disabled_double_click(self, item):
        if item:
            self._enable_mods([item.mod.id])

    def _enable_mods(self, mod_ids: List[str]):
        self._show_mod_move(self.mod_service.enable_mods(mod_ids), ListType.ENABLED)

    def _disable_mods(self, mod_ids: List[str]):
        if self._confirm_disable_dependencies(mod_ids):
            self._show_mod_move(self.mod_service.disable_mods(mod_ids), ListType.DISABLED)

    def _disable_selected_mods(self):
        self._disable_mods(self._selected_mod_ids(self.enabled_list))

    def _on_enabled_double_click(self, item):
        if item:
            self._disable_mods([item.mod.id])

    def _on_mods_dropped(self, mod_ids: List[str], target: ListType, before_id: str | None):
        if target == ListType.DISABLED and not self._confirm_disable_dependencies(mod_ids):
            return
        self._show_mod_move(self.mod_service.move_mods(mod_ids, target, before_id), target)

    def _confirm_disable_dependencies(self, mod_ids):
        resolver = self.mod_service.resolver
        if not resolver:
            return True
        previous = self.mod_service.enabled_mod_order
        impacts = resolver.disable_impacts(previous, mod_ids)
        if not impacts:
            return True
        details = self._describe_missing_dependencies(resolver, impacts)
        summary = [tr("dependency_disable_message"), "", *details[:_DISABLE_PREVIEW_LIMIT]]
        if len(details) > _DISABLE_PREVIEW_LIMIT:
            summary.extend(("", tr("validation_issues_count").format(len(details))))
        dialog = QMessageBox(QMessageBox.Icon.Question, tr("dependency_disable_title"), "\n".join(summary),
                              QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        if len(details) > _DISABLE_PREVIEW_LIMIT:
            dialog.setDetailedText("\n".join(details))
        try:
            accepted = dialog.exec() == QMessageBox.StandardButton.Yes
        finally:
            dialog.deleteLater()
        return accepted and resolver is self.mod_service.resolver and previous == self.mod_service.enabled_mod_order

    @staticmethod
    def _describe_missing_dependencies(resolver, missing):
        return [tr("dependency_missing", resolver.mods[mod_id].display_name, ", ".join(references))
                for mod_id, references in missing.items()]

    def _show_mod_move(self, result, target: ListType, *, select: bool = True):
        change = result.change
        if change is None:
            return

        self._refresh_mod_lists(change.enabled_order_changed, change.disabled_order_changed,
                                selection=(target, result.affected_mods) if select else None)

    def _enable_all_mods(self):
        self._show_mod_move(self.mod_service.enable_all_mods(), ListType.ENABLED, select=False)

    def _disable_all_mods(self):
        self._show_mod_move(self.mod_service.disable_all_mods(), ListType.DISABLED, select=False)

    def _move_mod_up(self):
        self._move_selected_mods(-1)

    def _move_mod_down(self):
        self._move_selected_mods(1)

    def _move_selected_mods(self, step: int):
        selected = self._selected_mod_ids(self.enabled_list)
        visible_ids = {
            item.mod.id for row in range(self.enabled_list.count())
            if not (item := self.enabled_list.item(row)).isHidden()
        }
        if self.mod_service.move_selected_mods(selected, visible_ids, step):
            self._refresh_mod_lists(True, False, selection=(ListType.ENABLED, selected))

    def _simple_sort(self):
        preview = self._profile_preview_state()
        if preview.resolver is None:
            QMessageBox.warning(self, tr("error_title"), tr("please_scan_first"))
            return
        current = self._snapshot_current_profile()
        if current is None:
            return

        previous = preview.enabled_order
        enabled = set(previous)
        desired = self._game_session.get_plugin_sort_order(previous)
        if preview != self._profile_preview_state():
            return
        if desired is None:
            try:
                desired, _ = preview.resolver.topological_sort(previous)
            except ValueError as error:
                message = str(error)
                if isinstance(error, DependencyCycleError):
                    message = f"{tr('msg_circular_dependency')} {' → '.join(error.cycle_path)}"
                QMessageBox.warning(self, tr("sort_error"), message)
                return
        if desired == previous:
            self.status_bar.showMessage(tr("profile_change_none"))
            return

        ordered = iter(desired)
        candidate = replace(current, mod_order=[next(ordered) if mod_id in enabled else mod_id
                                                for mod_id in current.mod_order])
        if not show_profile_changes(self, tr("confirm_sort_title"), current, candidate, action=tr("profile_sort_apply")):
            return
        if not self._record_order_checkpoint(preview, "sort", current):
            return
        if not self.mod_service.reorder_enabled_mods(desired):
            return
        self._last_sort = _SortUndo(preview.session_token, preview.profile_name, previous, desired)
        self._refresh_mod_lists(True, False)
        self.status_bar.showMessage(tr("sort_completed"))

    def _undo_simple_sort(self):
        undo = self._last_sort
        if (undo is not None and undo.session_token == self._game_session.token
                and undo.profile_name == self.current_profile_name
                and undo.sorted_order == self.mod_service.enabled_mod_order
                and self.mod_service.reorder_enabled_mods(undo.previous_order)):
            self._last_sort = None
            self._refresh_mod_lists(True, False)
            self.status_bar.showMessage(tr("profile_sort_undone"))
            return
        QMessageBox.information(self, tr("profile_sort_undo"), tr("profile_sort_undo_unavailable"))

    def _check_issues(self):
        if not self.mod_service.resolver:
            QMessageBox.warning(self, tr("error_title"), tr("please_scan_first"))
            return
        self._validate_debouncer.cancel()
        self._show_issue_results_when_ready = self._refresh_mod_validation()
        if not self._show_issue_results_when_ready:
            self._show_issues_dialog()

    def _show_issues_dialog(self):
        enabled = self.mod_service.get_enabled_mods()
        issues = self._collect_enabled_mod_issues(enabled)
        if not issues:
            QMessageBox.information(self, tr("validation_result"), tr("no_issues_found"))
            return
        preview = self._profile_preview_state()
        can_repair = any(mod.has_issue(ModIssueStatus.ORDER_ERROR) or
                         mod.has_issue(ModIssueStatus.MISSING_DEPENDENCIES) for mod in enabled)
        requested = ValidationResultDialog.review(issues, self.base_font_size, self, allow_repair=can_repair)
        if requested and preview == self._profile_preview_state():
            self._repair_dependencies()

    def _record_order_checkpoint(self, preview: ProfilePreviewState, reason, profile):
        if preview != self._profile_preview_state():
            return False
        if self.config_manager.record_profile_checkpoint(preview.profile_name, reason, profile):
            return True
        QMessageBox.warning(self, tr("error_title"), tr("profile_history_save_failed"))
        return False

    def _repair_dependencies(self):
        preview = self._profile_preview_state()
        resolver = preview.resolver
        if resolver is None:
            return
        before = self._snapshot_current_profile()
        if before is None:
            return
        previous = preview.enabled_order
        selections = {}
        try:
            while (plan := resolver.plan_repair(previous, selections)).choices:
                chosen = review_dependency_choices(self, plan.choices, resolver.mods)
                if not chosen or preview != self._profile_preview_state():
                    return
                selections.update(chosen)
        except DependencyCycleError as error:
            names = [resolver.mods[mod_id].display_name for mod_id in error.cycle_path]
            QMessageBox.warning(self, tr("dependency_repair"), f"{tr('msg_circular_dependency')} {' → '.join(names)}")
            return

        details = self._describe_missing_dependencies(resolver, plan.missing)
        conflicts = None
        if plan.conflicts:
            names = {mod_id: resolver.mods[mod_id].display_name for mod_id in plan.order}
            conflicts = ProfileConflictModel(plan.conflicts, names)
        after = self.mod_service.manager.snapshot_profile(before, enabled_order=plan.order)
        action = tr("dependency_apply_repair") if plan.order != previous else None
        if not show_profile_changes(self, tr("dependency_repair"), before, after,
                                    details=details, conflicts=conflicts, action=action):
            return
        if action is None or not self._record_order_checkpoint(preview, "repair", before):
            return
        self._show_mod_move(self.mod_service.apply_dependency_repair(plan.order), ListType.ENABLED, select=False)

    @staticmethod
    def _collect_enabled_mod_issues(enabled_mods: list[Mod]) -> list[ValidationIssue]:
        issues = []
        status_extension = get_issue_extension()

        for position, mod in enumerate(enabled_mods, 1):
            if not mod.issue_status_set:
                continue

            for issue_type in EnumExtension.PREDEFINE_MOD_ISSUES_STATUS:
                if not mod.has_visible_issue(issue_type):
                    continue
                label = tr(status_extension.get_issue_label_key(issue_type))
                details = mod.get_issue_details(issue_type)
                if not details:
                    details = [label]
                elif issue_type == ModIssueStatus.MISSING_DEPENDENCIES:
                    details = [f"{label} ({', '.join(details)})"]
                issues.extend(ValidationIssue(position, mod.display_name, detail) for detail in details)

        return issues

    def _auto_validate_load_order(self):
        self._validate_debouncer.trigger()

    def _do_auto_validate_load_order(self):
        scheduled = self._refresh_mod_validation()
        if self._show_issue_results_when_ready and not scheduled:
            self._show_issue_results_when_ready = False
            self._show_issues_dialog()

    def _refresh_mod_validation(self) -> bool:
        if self.mod_service.resolver is None:
            return False
        changed = self.mod_service.refresh_diagnostics(self._describe_order_error)
        scheduled = self._schedule_plugin_analysis()
        if changed:
            self._refresh_mod_issues()
        return scheduled

    def _refresh_mod_issues(self):
        self.info_panel.refresh_issue_badges()
        self._invalidate_plugin_highlights()
        self._update_issue_sensitive_lists()
        self._update_status()

    @staticmethod
    def _describe_order_error(violation):
        key = "error_should_load_before" if violation.relation == "before" else "error_should_load_after"
        return tr(key).format(violation.mod_name, violation.target_original_id)
