from collections import Counter
from typing import List, Dict, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)

from core.profile_import import ProfileImport
from yh_mods_manager_sdk import ModSource
from ..dialogs.validation_list_dialog import ValidationListDialog
from ..i18n import tr
from yh_mods_manager_sdk.ui_enums import PropertyName, ButtonType
from ..ui_enums import LabelType, ScrollAreaType
from .choice_table import ChoiceForm, ChoiceOptions, ChoiceRow, ChoiceTable


_INLINE_REVIEW_LIMIT = 24


class MissingModsDialog(ValidationListDialog):
    def __init__(self, missing_mods: List[Dict[str, Optional[str]]], profile_name: str = "", base_font_size: int = 14,
                 parent=None, *, import_plan: ProfileImport | None = None):
        self._missing_mods = missing_mods
        self._profile_name = profile_name
        self._import_plan = import_plan
        self._replacement_choices: ChoiceForm | ChoiceTable | None = None
        super().__init__(base_font_size, parent)
        self.copy_btn.setVisible(bool(missing_mods))
        if import_plan:
            self.resize(840, 530)

    def _get_config_key(self) -> str:
        return 'missing_mods_dialog'

    def _get_window_title_key(self) -> str:
        if self._import_plan:
            return "profile_replacements_title"
        return "missing_mods_title"

    def _get_info_text(self) -> str:
        if self._import_plan:
            return tr("profile_replacements_info")
        count = len(self._missing_mods)
        if self._profile_name:
            return tr("missing_mods_info_with_profile").format(self._profile_name, count)
        return tr("missing_mods_info").format(count)

    def _create_content(self, config_key: str) -> QWidget:
        if self._import_plan:
            rows, initial = self._replacement_rows()
        else:
            rows, initial = [], {}
        if len(rows) + len(self._missing_mods) <= _INLINE_REVIEW_LIMIT:
            return self._create_inline_review(rows, initial)

        if rows:
            self._replacement_choices = ChoiceTable(
                rows, row_title=tr("profile_replacement_exported", "").strip(),
                empty_label=tr("profile_replacement_skip"), initial=initial, exclusive=True, parent=self,
            )
            if not self._missing_mods:
                return self._replacement_choices
        missing = QPlainTextEdit("\n".join(self._missing_lines()), self)
        missing.setReadOnly(True)
        missing.setProperty(PropertyName.SCROLL_AREA_TYPE.value, ScrollAreaType.VALIDATION.value)
        if self._replacement_choices is None:
            return missing
        tabs = QTabWidget(self)
        tabs.addTab(self._replacement_choices, tr("profile_replacements_title"))
        tabs.addTab(missing, f"{tr('missing_mods_title')} ({len(self._missing_mods)})")
        return tabs

    def _create_inline_review(self, rows, initial):
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setProperty(PropertyName.SCROLL_AREA_TYPE.value, ScrollAreaType.VALIDATION.value)
        content = QWidget(scroll)
        layout = QVBoxLayout(content)
        if rows:
            self._replacement_choices = ChoiceForm(rows, empty_label=tr("profile_replacement_skip"),
                                                   initial=initial, parent=content)
            layout.addWidget(self._replacement_choices)
            if self._missing_mods:
                layout.addWidget(QLabel(tr("missing_mods_title"), content))
        for name, details in self._missing_details():
            for text, label_type in ((name, LabelType.MISSING_MOD_NAME), (details, LabelType.MISSING_MOD_DETAIL)):
                label = QLabel(text, content)
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setWordWrap(True)
                label.setProperty(PropertyName.LABEL_TYPE.value, label_type.value)
                layout.addWidget(label)
            layout.addSpacing(6)
        layout.addStretch()
        scroll.setWidget(content)
        return scroll

    def _replacement_rows(self) -> tuple[list[ChoiceRow], dict[str, str]]:
        plan = self._import_plan
        # The import plan reuses each candidate group across matching missing entries.
        group_sizes = Counter(map(id, plan.replacements.values()))
        groups = {id(replacement): replacement for replacement in plan.replacements.values()}
        options_by_group = {}
        candidate_counts = Counter()
        for key, replacement in groups.items():
            options = ChoiceOptions.from_entries((mod.id, self._describe_reference(
                mod.to_reference(), show_identity=not replacement.same_identity, candidate=True,
            )) for mod in replacement.candidates)
            options_by_group[key] = options
            candidate_counts.update(dict.fromkeys(options.rows_by_id, group_sizes[key]))

        rows = []
        initial = {}
        for mod_id, replacement in plan.replacements.items():
            reference = plan.profile.mod_references[mod_id]
            match_key = ("profile_replacement_identity_match" if replacement.same_identity
                         else "profile_replacement_id_match")
            description = self._describe_reference(reference, show_identity=not replacement.same_identity)
            rows.append(ChoiceRow(mod_id, f"{description} · {tr(match_key)}", options_by_group[id(replacement)]))
            if (replacement.same_identity and len(replacement.candidates) == 1
                    and candidate_counts[replacement.candidates[0].id] == 1):
                initial[mod_id] = replacement.candidates[0].id
        return rows, initial

    @staticmethod
    def _describe_reference(reference: dict, *, show_identity: bool, candidate: bool = False) -> str:
        name = reference.get("name") or reference.get("original_id") or reference["id"]
        source = ModSource.from_dict(reference["source"])
        source_type = {
            "local": tr("mod_type_local"),
            "workshop": tr("mod_type_workshop"),
            "builtin": tr("source_builtin"),
        }.get(source.type, source.type)
        provenance = " / ".join(value for value in (source_type, source.provider, source.item_id) if value)
        version = reference.get("version")
        version_text = version if isinstance(version, str) and version.strip() else tr("unknown")
        details = [provenance, f"{tr('info_version')} {version_text}"]
        if show_identity:
            details.append(" / ".join(reference["identity"]["key"]))
        if candidate:
            details.append(str(name))
        else:
            details.insert(0, str(name))
        return " · ".join(details)

    def selected_replacements(self) -> dict[str, str]:
        return self._replacement_choices.selections() if self._replacement_choices is not None else {}

    def _missing_details(self):
        for mod_info in self._missing_mods:
            display_name = mod_info.get('display_name', mod_info.get('id', 'Unknown'))
            mod_id = mod_info.get('id', '')
            source = ModSource.from_dict(mod_info['source']) if mod_info.get('source') else None

            if source:
                provenance = " / ".join(value for value in
                                        (source.type, source.provider, source.item_id) if value)
                yield display_name, f"ID: {mod_id} | {provenance}"
            else:
                yield display_name, f"ID: {mod_id}"

    def _missing_lines(self):
        return (f"• {name} | {details}" for name, details in self._missing_details())

    def _get_copy_text(self) -> str:
        return "\n".join([tr("missing_mods_copy_header"), *self._missing_lines()])

    def _get_copy_button_text(self) -> str:
        return "copy_missing_mods"

    def _get_reset_copy_button_text(self) -> str:
        return "copy_missing_mods"

    def _create_action_buttons(self, btn_layout: QHBoxLayout):
        btn_layout.addStretch()

        cancel_btn = QPushButton(tr("cancel"))
        cancel_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.STANDARD.value)
        cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(cancel_btn)

        confirm_btn = QPushButton(tr("continue_import"))
        confirm_btn.setProperty(PropertyName.BUTTON_TYPE.value, ButtonType.ACCENT.value)
        confirm_btn.clicked.connect(self.accept)
        btn_layout.addWidget(confirm_btn)

    @staticmethod
    def review_profile_import(plan: ProfileImport, profile_name: str, base_font_size: int,
                              parent=None) -> dict[str, str] | None:
        if not plan.missing_mods and not plan.replacements:
            return {}
        dialog = MissingModsDialog(plan.missing_mods, profile_name, base_font_size, parent,
                                   import_plan=plan if plan.replacements else None)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                return dialog.selected_replacements()
            return None
        finally:
            dialog.deleteLater()
