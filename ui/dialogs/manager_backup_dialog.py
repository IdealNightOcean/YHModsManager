from pathlib import Path

from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLineEdit, QMessageBox,
    QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from core.config_manager import ConfigManager
from core.manager_backup import ManagerBackup
from ui.dialogs.background_task_dialog import run_background_task
from ui.i18n import tr


def export_manager_backup(parent, backup: ManagerBackup, loader):
    title = tr("manager_backup_export")
    filename, _ = QFileDialog.getSaveFileName(
        parent, title, "YHModsManager.yhbackup.json", tr("manager_backup_filter"),
    )
    if not filename:
        return
    try:
        plugins = backup.plugin_versions(loader)
        run_background_task(parent, title, lambda: backup.export(Path(filename), plugins))
    except (OSError, ValueError) as error:
        QMessageBox.warning(parent, title, tr("manager_backup_error", str(error)))
        return
    QMessageBox.information(parent, title, tr("manager_backup_saved"))


def restore_manager_backup(parent, backup: ManagerBackup, loader) -> bool:
    title = tr("manager_backup_restore")
    filename, _ = QFileDialog.getOpenFileName(parent, title, "", tr("manager_backup_filter"))
    if not filename:
        return False
    modes = [tr("manager_backup_merge"), tr("manager_backup_overwrite")]
    mode, accepted = QInputDialog.getItem(parent, title, tr("manager_backup_mode"), modes, 0, False)
    if not accepted:
        return False
    try:
        def prepare_preview():
            changes, expected = backup.read_preview(Path(filename), overwrite=mode == modes[1])
            return changes, expected, _unavailable_paths(backup, changes)

        changes, expected, paths = run_background_task(parent, title, prepare_preview)
        installed = backup.plugin_versions(loader)
        if not _preview_restore(parent, changes, expected, installed, paths):
            return False
        run_background_task(parent, title, lambda: backup.restore(changes))
    except (OSError, TypeError, ValueError) as error:
        QMessageBox.warning(parent, title, tr("manager_backup_error", str(error)))
        return False
    QMessageBox.information(parent, title, tr("manager_backup_restored"))
    return True


def _preview_restore(parent, changes, expected, installed, paths):
    dialog = QDialog(parent)
    dialog.setWindowTitle(tr("manager_backup_restore"))
    dialog.resize(760, 520)
    layout = QVBoxLayout(dialog)
    contents = QPlainTextEdit(dialog)
    contents.setReadOnly(True)
    lines = [f"{tr('manager_backup_' + change.status)} · {change.name}" for change in changes]
    for name, plugin in expected.items():
        current = installed.get(name)
        if current is None:
            lines.append(tr("manager_backup_plugin_missing", name, plugin["version"]))
        elif current != plugin:
            lines.append(tr("manager_backup_plugin_version", name, plugin["version"], current["version"]))
    contents.setPlainText("\n".join(lines))
    layout.addWidget(contents)

    edits = []
    if paths:
        scroll = QScrollArea(dialog)
        scroll.setWidgetResizable(True)
        fields = QWidget(scroll)
        form = QFormLayout(fields)
        for game, key, target in paths:
            row = QHBoxLayout()
            edit = QLineEdit(target[key], fields)
            edit.setPlaceholderText(tr("manager_backup_path_hint"))
            browse = QPushButton(tr("browse"), fields)
            browse.clicked.connect(lambda _, field=edit: _browse_directory(dialog, field))
            row.addWidget(edit)
            row.addWidget(browse)
            label = tr("game_config_dir_path_title" if key == "game_config_dir_path" else key)
            form.addRow(f"{game} · {label}", row)
            edits.append((edit, target, key))
        scroll.setWidget(fields)
        layout.addWidget(scroll)

    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
    restore = buttons.addButton(tr("manager_backup_apply"), QDialogButtonBox.ButtonRole.AcceptRole)
    restore.setEnabled(any(change.status in ("new", "replace") for change in changes))
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        for edit, target, key in edits:
            target[key] = edit.text().strip()
        return True
    finally:
        dialog.deleteLater()


def _unavailable_paths(backup, changes):
    paths = []
    for change in changes:
        if change.status not in ("new", "replace") or not change.name.startswith("games/"):
            continue
        _, game, *parts = change.name.split("/")
        if parts == [ConfigManager.GAME_SETTINGS_FILE]:
            paths.extend((game, key, change.data)
                         for key in backup.PATH_FIELDS if _path_unavailable(change.data.get(key)))
            custom = change.data.get("custom_paths", {})
            paths.extend((game, key, custom) for key, value in custom.items() if _path_unavailable(value))
    return paths


def _path_unavailable(value):
    return bool(value) and not Path(value).exists()


def _browse_directory(parent, field):
    selected = QFileDialog.getExistingDirectory(parent, tr("browse"), field.text())
    if selected:
        field.setText(selected)
