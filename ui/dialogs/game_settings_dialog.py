import logging
import os
from functools import partial

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QGroupBox, QFileDialog, QMessageBox, QWidget, QTableWidget,
    QTableWidgetItem, QHeaderView, QAbstractItemView, QComboBox, QFormLayout
)

from core.config_manager import ConfigManager
from core.manager_collection import ManagerCollection
from plugin_system.plugin_loader import get_plugin_loader
from yh_mods_manager_sdk import GameAdapter, GamePaths, PlatformUtils, StatusType
from utils.steam_detector import SteamDetector
from ..i18n import tr
from ..plugin_compatibility import compatibility_details
from ..styles import refresh_widget_style, get_ui_constant
from ..theme_manager import get_color
from yh_mods_manager_sdk.ui_enums import PropertyName

logger = logging.getLogger(__name__)

_PATH_LABELS = {
    "game_dir_path": ("game_dir_path_title", "game_dir_path", "game_dir_path"),
    "local_mod_dir_path": ("local_mod_dir_path_title", "local_mod_dir_path_placeholder", "local_mod_dir_path_title"),
    "workshop_dir_path": ("workshop_dir_path_title", "workshop_dir_path_placeholder", "workshop_dir_path"),
    "game_config_dir_path": ("game_config_dir_path_title", "game_config_dir_path_placeholder", "game_config_dir_path_title"),
    "default_save_dir_path": ("default_save_dir_path", "default_save_dir_path_placeholder", "default_save_dir_path_title"),
}


class GameSettingsDialog(QDialog):
    def __init__(self, current_paths: GamePaths, parent=None, *,
                 game_adapter: GameAdapter, config_manager: ConfigManager, manager_collection: ManagerCollection):
        super().__init__(parent)
        self._custom_paths = current_paths.custom_paths.copy()
        self._result_paths: GamePaths | None = None
        self._game_adapter = game_adapter
        self._config_manager = config_manager
        self._game_setting_controls: dict[str, QComboBox] = {}
        self._path_inputs: dict[str, QLineEdit] = {}
        self._path_status: dict[str, QLabel] = {}
        self._path_validators = {
            "game_dir_path": game_adapter.validate_game_dir_path,
            "game_config_dir_path": os.path.isdir,
            "default_save_dir_path": os.path.isdir,
        }

        self.setWindowTitle(tr("game_settings"))
        self.setMinimumWidth(get_ui_constant('game_settings_dialog', 'main_min_width', 700))
        self.setMinimumHeight(get_ui_constant('game_settings_dialog', 'main_min_height', 850))

        self._init_ui(current_paths, manager_collection)
        self._load_custom_paths_to_table()

    def _init_ui(self, current_paths: GamePaths, manager_collection: ManagerCollection):
        layout = QVBoxLayout(self)

        loader = get_plugin_loader()
        info = loader.get_current_plugin_info()
        if info is not None and self._game_adapter is loader.get_current_adapter():
            details = compatibility_details(loader, info)
            if details:
                warning_label = QLabel(details)
                warning_label.setTextFormat(Qt.TextFormat.PlainText)
                warning_label.setWordWrap(True)
                warning_label.setStyleSheet(f"color: {get_color('error')};")
                layout.addWidget(warning_label)

        layout.addWidget(self._create_game_name_section())
        layout.addWidget(self._create_auto_detect_section())
        for field in _PATH_LABELS:
            layout.addWidget(self._create_path_section(field, getattr(current_paths, field)))

        self._add_game_setting_choices(layout, manager_collection)
        layout.addWidget(self._create_custom_paths_section(), 1)

        layout.addLayout(self._create_button_layout())

    def _add_game_setting_choices(self, layout: QVBoxLayout, manager_collection: ManagerCollection):
        choices = self._game_adapter.get_game_setting_choices(manager_collection)
        if not choices:
            return
        form = QFormLayout()
        for choice in choices:
            combo = QComboBox()
            for value, text in choice.options:
                combo.addItem(text, value)
            value = self._config_manager.get_game_setting(choice.key, choice.default)
            index = combo.findData(value)
            combo.setCurrentIndex(index if index >= 0 else combo.findData(choice.default))
            form.addRow(choice.title, combo)
            self._game_setting_controls[choice.key] = combo
        layout.addLayout(form)

    def get_game_setting_updates(self) -> dict[str, str]:
        values = {
            key: combo.currentData()
            for key, combo in self._game_setting_controls.items()
        }
        if self.game_name_edit.isModified():
            values["custom_game_name"] = self.game_name_edit.text().strip()
        return {key: value for key, value in values.items()
                if self._config_manager.get_game_setting(key) != value}

    def _create_game_name_section(self) -> QWidget:
        group = QGroupBox(tr("game_name"))
        layout = QHBoxLayout(group)

        layout.addWidget(QLabel(tr("game_name")))

        self.game_name_edit = QLineEdit()
        game_info = self._game_adapter.get_game_info()
        default_name = game_info.default_name if game_info else ""
        self.game_name_edit.setPlaceholderText(default_name or tr("game_name_placeholder"))
        self.game_name_edit.setText(self._config_manager.get_custom_game_name() or default_name)
        layout.addWidget(self.game_name_edit, 1)

        reset_btn = QPushButton(tr("reset"))
        reset_btn.clicked.connect(self._reset_game_name)
        layout.addWidget(reset_btn)

        return group

    def _reset_game_name(self):
        self.game_name_edit.clear()
        self.game_name_edit.setModified(True)

    def _create_auto_detect_section(self) -> QWidget:
        group = QGroupBox(tr("auto_detect"))
        layout = QHBoxLayout(group)

        self.auto_detect_btn = QPushButton(tr("auto_detect_steam"))
        self.auto_detect_btn.clicked.connect(self._auto_detect_paths)
        layout.addWidget(self.auto_detect_btn)

        self.detect_status = QLabel("")
        layout.addWidget(self.detect_status)
        layout.addStretch()

        return group

    def _create_path_section(self, field: str, value: str) -> QWidget:
        title, placeholder, browse_title = _PATH_LABELS[field]
        group = QGroupBox(tr(title))
        layout = QHBoxLayout(group)
        layout.addWidget(QLabel(tr("path")))

        edit = self._path_inputs[field] = QLineEdit(value)
        edit.setPlaceholderText(tr(placeholder))
        layout.addWidget(edit, 1)

        open_btn = QPushButton(tr("open_menu"))
        open_btn.clicked.connect(lambda: self._open_path_with_check(edit.text().strip()))
        layout.addWidget(open_btn)

        browse_btn = QPushButton(tr("browse") + "...")
        browse_btn.clicked.connect(partial(self._browse_path, field, browse_title))
        layout.addWidget(browse_btn)

        if field == "game_dir_path":
            validate_btn = QPushButton(tr("validate"))
            validate_btn.clicked.connect(partial(self._validate_path, field))
            layout.addWidget(validate_btn)

        status = self._path_status[field] = QLabel()
        layout.addWidget(status)
        return group

    def _create_custom_paths_section(self) -> QWidget:
        group = QGroupBox(tr("custom_paths_title"))
        layout = QVBoxLayout(group)

        self.custom_paths_table = QTableWidget()
        self.custom_paths_table.setColumnCount(2)
        self.custom_paths_table.setHorizontalHeaderLabels([tr("custom_path_key"), tr("custom_path_value")])
        self.custom_paths_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.custom_paths_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.custom_paths_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.custom_paths_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.custom_paths_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.custom_paths_table.cellDoubleClicked.connect(self._edit_custom_path)
        self.custom_paths_table.verticalHeader().setVisible(False)
        layout.addWidget(self.custom_paths_table)

        btn_layout = QHBoxLayout()

        add_btn = QPushButton(tr("add_custom_path"))
        add_btn.clicked.connect(lambda: self._show_custom_path_editor())
        btn_layout.addWidget(add_btn)

        open_btn = QPushButton(tr("open_selected"))
        open_btn.clicked.connect(self._open_custom_path)
        btn_layout.addWidget(open_btn)

        edit_btn = QPushButton(tr("edit"))
        edit_btn.clicked.connect(self._edit_custom_path)
        btn_layout.addWidget(edit_btn)

        remove_btn = QPushButton(tr("remove_selected"))
        remove_btn.clicked.connect(self._remove_custom_path)
        btn_layout.addWidget(remove_btn)

        btn_layout.addStretch()

        layout.addLayout(btn_layout)

        return group

    def _create_button_layout(self) -> QHBoxLayout:
        layout = QHBoxLayout()
        layout.addStretch()

        ok_btn = QPushButton(tr("ok"))
        ok_btn.clicked.connect(self._accept_settings)
        layout.addWidget(ok_btn)

        cancel_btn = QPushButton(tr("cancel"))
        cancel_btn.clicked.connect(self.reject)
        layout.addWidget(cancel_btn)

        return layout

    def _load_custom_paths_to_table(self):
        self.custom_paths_table.setRowCount(0)
        for key, path in self._custom_paths.items():
            row = self.custom_paths_table.rowCount()
            self.custom_paths_table.insertRow(row)
            self.custom_paths_table.setItem(row, 0, QTableWidgetItem(key))
            self.custom_paths_table.setItem(row, 1, QTableWidgetItem(path))

    def _edit_custom_path(self):
        current_row = self.custom_paths_table.currentRow()
        if current_row < 0:
            QMessageBox.information(self, tr("info"), tr("select_row_first"))
            return

        key_item = self.custom_paths_table.item(current_row, 0)
        path_item = self.custom_paths_table.item(current_row, 1)
        if not key_item or not path_item:
            return

        self._show_custom_path_editor(key_item.text(), path_item.text())

    def _show_custom_path_editor(self, old_key: str = "", old_path: str = ""):
        dialog = CustomPathDialog(self, old_key, old_path)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            key, path = dialog.get_values()
        finally:
            dialog.deleteLater()
        if old_key != key:
            self._custom_paths.pop(old_key, None)
        self._custom_paths[key] = path
        self._load_custom_paths_to_table()

    def _remove_custom_path(self):
        current_row = self.custom_paths_table.currentRow()
        if current_row < 0:
            return

        key_item = self.custom_paths_table.item(current_row, 0)
        if key_item:
            self._custom_paths.pop(key_item.text(), None)
            self._load_custom_paths_to_table()

    def _open_path_with_check(self, path: str):
        if not path:
            QMessageBox.warning(self, tr("error_title"), tr("path_empty"))
            return
        if not os.path.exists(path):
            QMessageBox.warning(self, tr("error_title"), tr("path_not_exist"))
            return
        PlatformUtils.open_path(path)

    def _open_custom_path(self):
        row = self.custom_paths_table.currentRow()
        if row >= 0:
            item = self.custom_paths_table.item(row, 1)
            if item is not None:
                self._open_path_with_check(item.text())

    def _auto_detect_paths(self):
        try:
            detected = self._game_adapter.create_detector().detect_game_dir_paths()
        except (Exception, SystemExit):
            logger.exception("Plugin path detection failed")
            self.detect_status.setText(tr("not_detected"))
            return

        for field, edit in self._path_inputs.items():
            path = getattr(detected, field, "")
            if isinstance(path, str) and path:
                edit.setText(path)
                self._set_path_status(field, StatusType.SUCCESS, "detected", "✓ ")
            elif field == "game_dir_path":
                self._set_path_status(field, StatusType.ERROR, "not_detected", "✗ ")
            else:
                self._set_path_status(field, StatusType.DISABLED, "not_detected", "— ")

        libraries_info = SteamDetector.get_steam_libraries_info()
        if libraries_info:
            self.detect_status.setText(tr("steam_libraries_detected").format(len(libraries_info)))
        else:
            self.detect_status.setText(tr("steam_not_detected"))

    def _browse_path(self, field: str, title: str):
        folder = QFileDialog.getExistingDirectory(self, tr(title))
        if folder:
            self._path_inputs[field].setText(folder)
            if field in self._path_validators:
                self._validate_path(field)

    def _set_path_status(self, field: str, status: StatusType, key: str, prefix: str = ""):
        label = self._path_status[field]
        label.setText(prefix + tr(key))
        label.setProperty(PropertyName.STATUS_TYPE.value, status.value)
        refresh_widget_style(label)

    def _validate_path(self, field: str) -> bool:
        path = self._path_inputs[field].text().strip()
        if not path:
            if field == "game_dir_path":
                self._set_path_status(field, StatusType.WARNING, "please_set_game_dir_path")
                return False
            self._set_path_status(field, StatusType.DISABLED, "optional", "— ")
            return True

        try:
            valid = bool(self._path_validators[field](path))
        except (Exception, SystemExit):
            logger.exception("Could not validate %s", field)
            valid = False
        if valid:
            self._set_path_status(field, StatusType.SUCCESS, "valid", "✓ ")
        else:
            self._set_path_status(field, StatusType.ERROR, "invalid", "✗ ")
        return valid

    def _accept_settings(self):
        paths = {field: edit.text().strip() for field, edit in self._path_inputs.items()}
        if not paths["game_dir_path"]:
            QMessageBox.warning(self, tr("error_title"), tr("please_set_game_dir_path"))
            return

        if not self._validate_path("game_dir_path"):
            reply = QMessageBox.question(
                self, tr("confirm_delete"), tr("confirm_save_invalid"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        if not (paths["local_mod_dir_path"] or paths["workshop_dir_path"]):
            QMessageBox.warning(self, tr("error_title"), tr("mod_path_required"))
            return

        self._result_paths = GamePaths(**paths, custom_paths=self._custom_paths.copy())
        self.accept()

    def get_paths(self) -> GamePaths | None:
        return self._result_paths


class CustomPathDialog(QDialog):
    def __init__(self, parent=None, key: str = "", path: str = ""):
        super().__init__(parent)
        self.setWindowTitle(tr("custom_path_dialog_title"))
        self.setMinimumWidth(500)

        self._init_ui()

        if key:
            self.key_edit.setText(key)
        if path:
            self.path_edit.setText(path)

    def _init_ui(self):
        layout = QVBoxLayout(self)

        key_layout = QHBoxLayout()
        key_layout.addWidget(QLabel(tr("custom_path_key") + ":"))
        self.key_edit = QLineEdit()
        self.key_edit.setPlaceholderText(tr("custom_path_key_placeholder"))
        layout.addLayout(key_layout)
        layout.addWidget(self.key_edit)

        path_layout = QHBoxLayout()
        path_layout.addWidget(QLabel(tr("custom_path_value") + ":"))
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText(tr("custom_path_value_placeholder"))
        path_layout.addWidget(self.path_edit, 1)

        browse_btn = QPushButton(tr("browse") + "...")
        browse_btn.clicked.connect(self._browse_path)
        path_layout.addWidget(browse_btn)

        layout.addLayout(path_layout)

        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        ok_btn = QPushButton(tr("ok"))
        ok_btn.clicked.connect(self._accept)
        btn_layout.addWidget(ok_btn)

        cancel_btn = QPushButton(tr("cancel"))
        cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(cancel_btn)

        layout.addLayout(btn_layout)

    def _browse_path(self):
        folder = QFileDialog.getExistingDirectory(self, tr("custom_path_value"))
        if folder:
            self.path_edit.setText(folder)

    def _accept(self):
        key = self.key_edit.text().strip()
        path = self.path_edit.text().strip()

        if not key:
            QMessageBox.warning(self, tr("error_title"), tr("custom_path_key_empty"))
            return

        if not path:
            QMessageBox.warning(self, tr("error_title"), tr("custom_path_value_empty"))
            return

        self.accept()

    def get_values(self) -> tuple:
        return self.key_edit.text().strip(), self.path_edit.text().strip()
