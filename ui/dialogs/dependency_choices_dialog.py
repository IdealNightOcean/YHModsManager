from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout

from ui.i18n import tr
from ui.widgets.choice_table import ChoiceOptions, ChoiceRow, ChoiceTable


def review_dependency_choices(parent, choices, mods) -> dict[str, str] | None:
    labels = {}
    rows = []
    for reference, candidates in choices.items():
        for mod_id in candidates:
            if mod_id in labels:
                continue
            mod = mods[mod_id]
            source = " / ".join(filter(None, (mod.source.type, mod.source.provider, mod.source.item_id)))
            labels[mod_id] = f"{mod.display_name} · {source} · {mod.version} · {mod.path or mod_id}"
        options = ChoiceOptions.from_entries((mod_id, labels[mod_id]) for mod_id in candidates)
        rows.append(ChoiceRow(reference, reference, options))

    dialog = QDialog(parent)
    dialog.setWindowTitle(tr("dependency_repair"))
    dialog.resize(780, 490)
    layout = QVBoxLayout(dialog)
    intro = QLabel(tr("dependency_choices_intro"), dialog)
    intro.setTextFormat(Qt.TextFormat.PlainText)
    intro.setWordWrap(True)
    layout.addWidget(intro)
    table = ChoiceTable(rows, row_title=tr("tag_dependency"), empty_label=tr("mod_choice_pending"),
                        advance=True, parent=dialog)
    layout.addWidget(table, 1)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, dialog)
    proceed = buttons.button(QDialogButtonBox.StandardButton.Ok)
    proceed.setEnabled(False)
    table.choices_changed.connect(lambda: proceed.setEnabled(table.has_selection()))
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    try:
        return table.selections() if dialog.exec() == QDialog.DialogCode.Accepted else None
    finally:
        dialog.deleteLater()
