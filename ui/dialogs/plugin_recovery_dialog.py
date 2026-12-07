from pathlib import Path

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QHeaderView, QLabel, QMessageBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from core.manager_backup import ManagerBackup
from ui.dialogs.manager_backup_dialog import export_manager_backup, restore_manager_backup
from ui.i18n import tr


class PluginRecoveryDialog(QDialog):
    def __init__(self, config, loader, log_dir: Path):
        super().__init__()
        self._config = config
        self.setWindowTitle(tr("plugin_recovery"))
        self.resize(900, 470)
        layout = QVBoxLayout(self)
        description = QLabel(tr("plugin_recovery_description"))
        description.setWordWrap(True)
        layout.addWidget(description)

        entries = list(loader.get_package_inventory())
        skipped = config.get_skipped_plugin_packages()
        records = loader.diagnostics.read()
        table = self._table = QTableWidget(len(entries), 3, self)
        table.setHorizontalHeaderLabels([tr("plugin_recovery_package"), tr("plugin_recovery_diagnostics"),
                                         tr("plugin_recovery_skip")])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for row, (kind, path, info) in enumerate(entries):
            key = loader.package_key(kind, path)
            title = f"{info.display_name} {info.plugin_version}\n{key}" if info else key
            table.setItem(row, 0, QTableWidgetItem(title))
            stages = records.get(key, {})
            lines = [] if info else [tr("plugin_recovery_unreadable")]
            if isinstance(stages, dict):
                for stage in ("load", "initialize", "scan"):
                    result = stages.get(stage)
                    if not isinstance(result, dict):
                        continue
                    status = tr("plugin_recovery_" + str(result.get("status")))
                    message = result.get("message") or ""
                    line = f"{tr('plugin_recovery_' + stage)} · {status} · {result.get('time', '')}"
                    lines.append(f"{line}\n{message}" if message else line)
            item = QTableWidgetItem("\n".join(lines) if lines else "—")
            item.setToolTip(item.text())
            table.setItem(row, 1, item)
            checkbox = QTableWidgetItem()
            checkbox.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            checkbox.setData(Qt.ItemDataRole.UserRole, key)
            checkbox.setCheckState(Qt.CheckState.Checked if key in skipped else Qt.CheckState.Unchecked)
            table.setItem(row, 2, checkbox)
        table.resizeRowsToContents()
        layout.addWidget(table)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Close)
        backup = ManagerBackup(config.config_dir, config.game_data_dir)
        export = buttons.addButton(tr("manager_backup_export"), QDialogButtonBox.ButtonRole.ActionRole)
        export.clicked.connect(lambda: export_manager_backup(self, backup, loader))
        restore = buttons.addButton(tr("manager_backup_restore"), QDialogButtonBox.ButtonRole.ActionRole)
        restore.clicked.connect(lambda: self.accept() if restore_manager_backup(self, backup, loader) else None)
        logs = buttons.addButton(tr("plugin_recovery_open_logs"), QDialogButtonBox.ButtonRole.ActionRole)
        logs.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_dir))))
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _save(self):
        skipped = self._config.get_skipped_plugin_packages()
        for row in range(self._table.rowCount()):
            checkbox = self._table.item(row, 2)
            key = checkbox.data(Qt.ItemDataRole.UserRole)
            if checkbox.checkState() == Qt.CheckState.Checked:
                skipped.add(key)
            else:
                skipped.discard(key)
        if self._config.set_skipped_plugin_packages(skipped):
            self.accept()
        else:
            QMessageBox.warning(self, tr("error_title"), tr("plugin_recovery_save_error"))
