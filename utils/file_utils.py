import logging
import os
import sys
from collections.abc import Iterable
from pathlib import Path

from PyQt6.QtCore import QIODevice, QSaveFile
from send2trash import send2trash

logger = logging.getLogger(__name__)


def get_resource_path(relative_path: str) -> str:
    if getattr(sys, 'frozen', False):
        base_path = sys._MEIPASS
    else:
        base_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)


def get_app_data_dir() -> str:
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def ensure_app_directories(app_info=None) -> str:
    from .app_info import get_app_info

    app_info = app_info if app_info is not None else get_app_info()
    app_dir = str(Path(get_app_data_dir()).resolve())
    paths = app_info["app_paths"]
    config_dir = os.path.join(app_dir, *paths["user_config"])
    plugins_dir = os.path.join(app_dir, *paths["plugins"])
    directories = [
        config_dir,
        os.path.join(config_dir, "i18n"),
        os.path.join(config_dir, "themes"),
        os.path.join(config_dir, "plugins"),
        plugins_dir,
        *(os.path.join(plugins_dir, name) for name in app_info["plugin_dirs"].values()),
        os.path.join(app_dir, *paths["plugin_cache"]),
        os.path.join(app_dir, *paths["logs_crash"]),
        os.path.join(app_dir, "game_data"),
        os.path.join(app_dir, "logs"),
        os.path.join(app_dir, "cache"),
    ]

    FileUtils.require_local_paths(app_dir, directories)
    for directory in directories:
        FileUtils.ensure_directory(directory)

    return app_dir


class FileUtils:
    @staticmethod
    def write_bytes_atomically(path: Path, chunks: Iterable[bytes]):
        path.parent.mkdir(parents=True, exist_ok=True)
        output = QSaveFile(str(path))
        if not output.open(QIODevice.OpenModeFlag.WriteOnly):
            raise OSError(f"{path.name}: {output.errorString()}")
        try:
            for data in chunks:
                if output.write(data) != len(data):
                    raise OSError(f"{path.name}: {output.errorString()}")
            if not output.commit():
                raise OSError(f"{path.name}: {output.errorString()}")
        except Exception:
            output.cancelWriting()
            raise

    @staticmethod
    def is_link(path: Path) -> bool:
        return path.is_symlink() or path.is_junction()

    @staticmethod
    def is_unredirected(path: Path) -> bool:
        return not FileUtils.is_link(path) and path.resolve() == Path(os.path.abspath(path))

    @staticmethod
    def require_local_paths(directory: str | Path, paths) -> None:
        root = Path(directory).resolve()
        for path in paths:
            target = Path(os.path.abspath(path))
            if target == root or not target.is_relative_to(root) or not FileUtils.is_unredirected(target):
                raise OSError(f"Application data path is redirected or outside its directory: {path}")

    @staticmethod
    def contains_links(directory: Path) -> bool:
        def raise_error(error: OSError):
            raise error

        for parent, directories, files in os.walk(directory, followlinks=False, onerror=raise_error):
            if any(FileUtils.is_link(Path(parent, name)) for name in (*directories, *files)):
                return True
        return False

    @staticmethod
    def move_to_trash(path: str) -> bool:
        try:
            send2trash(path)
            logger.debug("Moved to trash: %s", path)
            return True
        except (OSError, ValueError) as exc:
            logger.warning("Failed to move %s to trash: %s", path, exc)
            return False

    @staticmethod
    def delete_file(filepath: str, use_trash: bool = True) -> bool:
        try:
            path = Path(filepath)
            if not path.exists():
                return True

            if use_trash:
                return FileUtils.move_to_trash(str(path))

            path.unlink()
            logger.debug(f"Deleted file: {filepath}")
            return True

        except (IOError, OSError) as e:
            logger.error(f"Failed to delete file {filepath}: {e}")
            return False

    @staticmethod
    def ensure_directory(dirpath: str) -> bool:
        try:
            Path(dirpath).mkdir(parents=True, exist_ok=True)
            return True
        except (IOError, OSError) as e:
            logger.error(f"Failed to create directory {dirpath}: {e}")
            return False
