"""Collect file and Workshop timestamps in the latest requested update-table load."""

import logging
import os
from dataclasses import dataclass
from datetime import datetime
from threading import Event

from PyQt6.QtCore import QThread, pyqtSignal

from services.steam_service import SteamAPIService
from workers.latest_task_coordinator import LatestTaskCoordinator
from yh_mods_manager_sdk import ModSource

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ModUpdateInput:
    id: str
    path: str
    source: ModSource


class _ModUpdateWorker(QThread):
    progress = pyqtSignal(int, int)
    local_ready = pyqtSignal(object)
    steam_ready = pyqtSignal(object)
    error = pyqtSignal(str)

    def __init__(self, mods: tuple[ModUpdateInput, ...], steam: SteamAPIService | None, force_steam: bool):
        super().__init__()
        self._mods = mods
        self._steam = steam
        self._force_steam = force_steam
        self._cancelled = Event()

    def cancel(self):
        self._cancelled.set()

    def run(self):
        try:
            if self._cancelled.is_set():
                return
            self.progress.emit(0, 0)
            local_times = self._collect_local_times()
            if self._cancelled.is_set():
                return
            self.local_ready.emit(local_times)

            if self._steam is None:
                return
            workshop_mods = [mod for mod in self._mods if mod.source.is_steam_workshop]
            if not workshop_mods:
                return
            workshop_ids = list(dict.fromkeys(mod.source.item_id for mod in workshop_mods))
            self.progress.emit(0, len(workshop_ids))
            info_by_id = self._steam.fetch_mod_info(
                workshop_ids, force=self._force_steam, cancelled=self._cancelled.is_set,
            )
            if not self._cancelled.is_set():
                self.steam_ready.emit({
                    mod.id: info.update_time for mod in workshop_mods
                    if (info := info_by_id.get(mod.source.item_id)) is not None and info.update_time is not None
                })
        except Exception as error:
            if not self._cancelled.is_set():
                logger.exception("Mod update data load failed")
                self.error.emit(str(error))

    def _collect_local_times(self) -> dict[str, datetime]:
        result = {}
        for mod in self._mods:
            if self._cancelled.is_set():
                break
            if mod.path:
                try:
                    result[mod.id] = datetime.fromtimestamp(os.path.getmtime(mod.path))
                except (OSError, ValueError, OverflowError) as error:
                    logger.debug("Failed to get mtime for %s: %s", mod.path, error)
        return result


class ModUpdateCoordinator(LatestTaskCoordinator):
    local_ready = pyqtSignal(object)
    steam_ready = pyqtSignal(object)
    error = pyqtSignal(str)

    def request(self, mods: tuple[ModUpdateInput, ...], steam: SteamAPIService | None, *, force_steam: bool):
        self._submit((mods, steam, force_steam))

    def _create_worker(self, request, generation: int) -> _ModUpdateWorker:
        worker = _ModUpdateWorker(*request)
        worker.local_ready.connect(lambda times: self._emit_current(generation, self.local_ready, times))
        worker.steam_ready.connect(lambda times: self._emit_current(generation, self.steam_ready, times))
        worker.error.connect(lambda message: self._emit_current(generation, self.error, message))
        return worker
