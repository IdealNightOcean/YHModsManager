import os
import sys
from pathlib import Path

from PyQt6.QtCore import QLockFile
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication, QMessageBox

from core.config_manager import ConfigManager
from core.manager_backup import ManagerBackup
from plugin_system.plugin_loader import get_plugin_loader
from yh_mods_manager_sdk import GameDetectorBase
from ui.i18n import Language, init_i18n, load_qt_translations
from ui.theme_manager import init_theme_manager
from ui.views.main_window import MainWindow
from utils.app_info import get_app_info
from utils.app_logger import get_app_logger, init_app_logger, get_logger
from utils.crash_handler import init_crash_handler, get_crash_handler
from utils.file_utils import ensure_app_directories, get_resource_path
from utils.steam_detector import SteamDetector


def _init_sdk_extensions():
    """初始化SDK扩展，注入主程序实现"""
    GameDetectorBase.set_steam_detector(
        detect_func=SteamDetector.detect_steam_install_path,
        get_libraries_func=SteamDetector.get_steam_libraries
    )


def _show_startup_data_error(app_info, config_dir, crash_handler, message_key, *args):
    saved_lang = ConfigManager.get_saved_language(app_info)
    language = next((lang for lang in Language if lang.value == saved_lang), None)
    i18n = init_i18n(config_dir, language)
    QMessageBox.warning(None, app_info["tool_name"], i18n.tr(message_key, *args))
    crash_handler.mark_normal_exit()


def main():
    _init_sdk_extensions()

    app_info = get_app_info()
    tool_name = app_info["tool_name"]
    app_paths = app_info["app_paths"]

    safe_mode = "--safe-mode" in sys.argv[1:]
    app = QApplication([sys.argv[0], *(arg for arg in sys.argv[1:] if arg != "--safe-mode")])
    try:
        app_dir = ensure_app_directories(app_info)
    except (OSError, RuntimeError, ValueError) as error:
        QMessageBox.warning(None, tool_name, str(error))
        return

    init_app_logger(tool_name, app_dir)
    logger = get_logger(__name__)
    logger.info("Application starting...")

    crash_path_parts = app_paths["logs_crash"]
    crash_handler = init_crash_handler(tool_name, os.path.join(app_dir, *crash_path_parts))

    if sys.platform == 'win32':
        icon_path = get_resource_path(os.path.join('icons', 'app_icon.ico'))
    else:
        icon_path = get_resource_path(os.path.join('icons', 'app_icon.png'))
    
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    config_path_parts = app_paths["user_config"]
    user_config_dir = os.path.join(app_dir, *config_path_parts)
    data_lock = QLockFile(os.path.join(app_dir, ".manager-data.lock"))
    data_lock.setStaleLockTime(0)
    if not data_lock.tryLock(0):
        _show_startup_data_error(app_info, user_config_dir, crash_handler, "manager_backup_data_busy")
        return
    try:
        ManagerBackup(user_config_dir, Path(app_dir) / ConfigManager.GAME_DATA_DIR).recover_interrupted()
    except (OSError, TypeError, ValueError) as error:
        _show_startup_data_error(app_info, user_config_dir, crash_handler, "manager_backup_error", str(error))
        return

    config = ConfigManager(app_data_dir=app_dir, app_info=app_info)
    saved_lang = config.get_language()
    language = next((lang for lang in Language if lang.value == saved_lang), None)
    i18n = init_i18n(user_config_dir, language)
    load_qt_translations(app, i18n.get_language().value)
    theme_manager = init_theme_manager(config_dir=user_config_dir, config_manager=config)
    theme_manager.load_saved_theme()
    theme_manager.apply_theme_to_app()

    if safe_mode:
        from ui.dialogs.plugin_recovery_dialog import PluginRecoveryDialog

        loader = get_plugin_loader()
        loader.initialize(str(Path(app_dir).joinpath(*app_paths["plugins"])),
                          config_manager=config, app_info=app_info, load_packages=False)
        dialog = PluginRecoveryDialog(config, loader, get_app_logger().log_dir)
        dialog.show()
        app.aboutToQuit.connect(crash_handler.mark_normal_exit)
        sys.exit(app.exec())

    window = MainWindow(config, i18n, app_info=app_info)

    crash_handler.update_crash_info({
        "当前游戏": window.game_adapter.game_id if window.game_adapter else "None",
        "当前配置": window.current_profile_name,
    })

    app.aboutToQuit.connect(cleanup_on_exit)

    if window.config_manager.is_window_maximized():
        window.showMaximized()
    else:
        window.show()

    sys.exit(app.exec())


def cleanup_on_exit():
    logger = get_logger(__name__)
    logger.info("Application shutting down...")

    crash_handler = get_crash_handler()
    crash_handler.mark_normal_exit()

    plugin_loader = get_plugin_loader()
    plugin_loader.cleanup()
    logger.info("Application shutdown complete")


if __name__ == "__main__":
    main()
