"""On-disk state for an installation that is verified on the next launch."""

import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from uuid import uuid4

from PyQt6.QtCore import QLockFile

from utils.file_utils import FileUtils


@dataclass(frozen=True)
class InstallationFailure:
    package: str
    reason: str
    interrupted: bool = False
    rollback_error: str = ""


def copy_atomically(source: Path, destination: Path, *, validate: Callable[[Path], bool] | None = None) -> bool:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            with source.open("rb") as original:
                shutil.copyfileobj(original, stream)
            stream.flush()
            os.fsync(stream.fileno())
        if validate is not None and not validate(temporary):
            return False
        temporary.replace(destination)
        return True
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class PluginInstallation:
    PENDING_SUFFIX = ".pending"
    TRIAL_SUFFIX = ".installing"

    def __init__(self, destination: Path):
        self.destination = destination
        self.pending = destination.with_name(destination.name + self.PENDING_SUFFIX)
        self.trial = destination.with_name(destination.name + self.TRIAL_SUFFIX)
        self.previous = self.trial / "previous.vpkg"
        self.ready = self.trial / "ready"
        self.config_backups = self.trial / "configs"
        self.code_id = self.trial / "code-id"
        self.lock = QLockFile(str(destination) + ".lock")
        self.lock.setStaleLockTime(0)

    @property
    def has_changes(self) -> bool:
        return self.pending.exists() or self.trial.exists()

    @property
    def installed_package(self) -> Path:
        """Return the last committed package while a trial is in progress."""
        return self.previous if self.ready.exists() else self.destination

    def begin(self) -> None:
        FileUtils.require_local_paths(self.destination.parent, (self.destination, self.pending, self.trial))
        self.trial.mkdir()
        if self.destination.exists():
            copy_atomically(self.destination, self.previous)
        self.ready.touch()
        self.pending.replace(self.destination)

    def back_up_config(self, config_dir: str, plugin_id: str) -> None:
        path = self._config_path(config_dir, plugin_id)
        if path is None:
            return
        backup = self.config_backups / plugin_id
        if (backup / "ready").exists():
            return
        backup.mkdir(parents=True, exist_ok=True)
        if path.exists():
            copy_atomically(path, backup / "previous.json")
        (backup / "ready").touch()

    def record_code(self, package_name: str) -> None:
        self._record(self.code_id, package_name)

    @staticmethod
    def _record(path: Path, value: str) -> None:
        temporary = path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)

    @staticmethod
    def _config_path(config_dir: str, plugin_id: str) -> Path | None:
        if isinstance(plugin_id, str) and re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", plugin_id):
            return Path(config_dir) / "plugins" / (plugin_id + ".json")
        return None

    def rollback(self, config_dir: str, cache_dir: Path) -> None:
        FileUtils.require_local_paths(self.destination.parent, (self.destination, self.pending, self.trial))
        if self.ready.exists() and not self.pending.exists():
            if self.previous.exists():
                copy_atomically(self.previous, self.destination)
            else:
                self.destination.unlink(missing_ok=True)
            self._restore_configs(config_dir)
            if self.code_id.exists():
                package_name = self.code_id.read_text(encoding="utf-8")
                if re.fullmatch(r"_yh_plugin_[0-9a-f]{32}", package_name):
                    code = cache_dir / package_name
                    if code.is_dir() and FileUtils.is_unredirected(code):
                        shutil.rmtree(code)
        self.pending.unlink(missing_ok=True)
        if self.trial.exists():
            self.finish()

    def _restore_configs(self, config_dir: str) -> None:
        if not self.config_backups.is_dir():
            return
        for backup in self.config_backups.iterdir():
            if not (backup / "ready").exists():
                continue
            path = self._config_path(config_dir, backup.name)
            if path is None:
                raise ValueError("Invalid plugin configuration backup")
            original = backup / "previous.json"
            if original.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                copy_atomically(original, path)
            else:
                path.unlink(missing_ok=True)

    def finish(self) -> None:
        # Renaming removes the rollback marker as a unit, even if cleanup is interrupted.
        FileUtils.require_local_paths(self.destination.parent, (self.trial,))
        discarded = self.trial.with_name(f".install-cleanup-{uuid4().hex}.tmp")
        self.trial.replace(discarded)
        shutil.rmtree(discarded, ignore_errors=True)
