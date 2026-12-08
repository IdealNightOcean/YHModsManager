from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QMessageBox

from plugin_system.plugin_installation import InstallationFailure
from plugin_system.plugin_loader import PluginInfo, PluginLoader
from ui.i18n import tr


def compatibility_details(loader: PluginLoader, info: PluginInfo) -> str:
    details = []
    if not info.sdk_compatible:
        details.append(tr("plugin_sdk_mismatch"))
    for kind, current, supported in loader.get_version_mismatches(info):
        key = "plugin_app_version_mismatch" if kind == "app" else "plugin_game_version_mismatch"
        details.append(tr(key).format(current=current, supported=supported))
    return "\n".join(details)


def plugin_warning_dialog(parent, message: str) -> QMessageBox:
    dialog = QMessageBox(QMessageBox.Icon.Warning, tr("plugin_compatibility_title"), "", parent=parent)
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    dialog.setText(message)
    return dialog


def warn_plugin_compatibility(parent, loader: PluginLoader, info: PluginInfo | None) -> None:
    if info is None:
        return
    details = compatibility_details(loader, info)
    if details:
        message = tr("plugin_compatibility_warning").format(name=info.display_name, version=info.plugin_version)
        plugin_warning_dialog(parent, f"{message}\n\n{details}").exec()


def show_installation_failure(parent, failure: InstallationFailure) -> None:
    message = tr("plugin_install_error").format(package=failure.package)
    reason = tr("plugin_install_interrupted") if failure.interrupted else failure.reason
    if failure.rollback_error:
        state = tr("plugin_install_rollback_error").format(error=failure.rollback_error)
    else:
        state = tr("plugin_install_rolled_back")
    dialog = QMessageBox(QMessageBox.Icon.Critical, tr("plugin_install"), "", parent=parent)
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    dialog.setText(f"{message}\n\n{reason}\n\n{state}")
    dialog.exec()


def show_plugin_removal_failure(parent, name: str, reason: str, *, retry: bool = False) -> None:
    dialog = QMessageBox(QMessageBox.Icon.Critical, tr("plugin_remove"), "", parent=parent)
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    message = tr("plugin_remove_error").format(name=name)
    if retry:
        message = f"{message}\n{tr('plugin_remove_retry')}"
    dialog.setText(f"{message}\n\n{reason}")
    dialog.exec()
