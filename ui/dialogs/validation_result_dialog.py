from dataclasses import dataclass

from PyQt6.QtWidgets import QPlainTextEdit, QPushButton
from yh_mods_manager_sdk.ui_enums import PropertyName

from ..i18n import tr
from ..styles import get_ui_constant
from ..ui_enums import ScrollAreaType
from .validation_list_dialog import ValidationListDialog


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    position: int
    mod_name: str
    message: str

    def display_text(self) -> str:
        return f"• [{self.position}] {self.mod_name}: {self.message}"


class ValidationResultDialog(ValidationListDialog):
    REPAIR = 2

    def __init__(self, issues: list[ValidationIssue], base_font_size: int = 14, parent=None,
                 *, allow_repair: bool = False):
        self._issue_count = len(issues)
        self._issue_text = "\n".join(issue.display_text() for issue in issues)
        self._allow_repair = allow_repair
        super().__init__(base_font_size, parent)

    def _create_action_buttons(self, btn_layout):
        if self._allow_repair:
            repair = QPushButton(tr("dependency_repair"))
            repair.clicked.connect(lambda: self.done(self.REPAIR))
            btn_layout.addWidget(repair)
        super()._create_action_buttons(btn_layout)

    def _get_config_key(self) -> str:
        return 'validation_result_dialog'

    def _get_window_title_key(self) -> str:
        return "validation_result"

    def _get_info_text(self) -> str:
        return tr("validation_issues_count").format(self._issue_count)

    def _create_content(self, config_key: str) -> QPlainTextEdit:
        details = QPlainTextEdit(self._issue_text)
        details.setReadOnly(True)
        details.setProperty(PropertyName.SCROLL_AREA_TYPE.value, ScrollAreaType.VALIDATION.value)
        details.document().setDocumentMargin(get_ui_constant(config_key, 'scroll_margin', 8))
        return details

    def _get_copy_text(self) -> str:
        header = tr("validation_errors_copy_header")
        return f"{header}\n{self._issue_text}" if self._issue_text else header

    def _get_copy_button_text(self) -> str:
        return "copy_validation_errors"

    def _get_reset_copy_button_text(self) -> str:
        return "copy_validation_errors"

    @staticmethod
    def review(issues: list[ValidationIssue], base_font_size: int, parent=None, *, allow_repair: bool) -> bool:
        """Display the issues and report whether the user requested a repair."""
        dialog = ValidationResultDialog(issues, base_font_size, parent, allow_repair=allow_repair)
        try:
            return dialog.exec() == ValidationResultDialog.REPAIR
        finally:
            dialog.deleteLater()
