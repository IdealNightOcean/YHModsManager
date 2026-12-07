import logging
from dataclasses import dataclass, field
from threading import Event

from PyQt6.QtCore import QThread, pyqtSignal

from yh_mods_manager_sdk import GameAdapter, GameMetadata, GamePaths, I18nProtocol, Mod, ModMetadata, ModParserBase

logger = logging.getLogger(__name__)


@dataclass
class ScanResult:
    mods: list[Mod]
    game_version: str = ""
    game_metadata: GameMetadata | None = None
    mod_metadata: list[ModMetadata | None] = field(default_factory=list)


class ScanWorker(QThread):
    results_ready = pyqtSignal(object)
    progress = pyqtSignal(int, int)
    error = pyqtSignal(str)

    def __init__(self, adapter: GameAdapter, paths: GamePaths, i18n: I18nProtocol | None = None):
        super().__init__()
        self._adapter = adapter
        self._paths = paths
        self._i18n = i18n
        self._cancelled = Event()

    def cancel(self):
        self._cancelled.set()

    def run(self):
        try:
            if self._cancelled.is_set():
                return
            parser = self._adapter.get_mod_parser(self._paths, i18n=self._i18n)
            if parser is None:
                raise ValueError("游戏插件未提供 Mod 解析器")
            if self._cancelled.is_set():
                return
            mods = parser.scan_all_mods()
            if self._cancelled.is_set():
                return
            self._validate_mods(mods)
            result = ScanResult(mods, self._read_game_version(parser))
            self._load_metadata(result)
            if not self._cancelled.is_set():
                self.results_ready.emit(result)
        except (Exception, SystemExit) as error:
            if not self._cancelled.is_set():
                logger.exception("Mod scan failed")
                self.error.emit(str(error))

    @staticmethod
    def _validate_mods(mods: list[Mod]):
        if not isinstance(mods, list) or any(not isinstance(mod, Mod) for mod in mods):
            raise TypeError("Game plugin scan must return a list of Mods")
        for mod in mods:
            if not isinstance(mod.id, str) or not mod.id:
                raise ValueError("Game plugin returned a Mod without a valid ID")
            for references in (mod.depended_modules, mod.load_before, mod.load_after, mod.incompatible_modules):
                if not isinstance(references, (list, tuple)) or any(not isinstance(ref, str) for ref in references):
                    raise TypeError(f"Game plugin returned invalid dependency information for Mod {mod.id}")

    @staticmethod
    def _read_game_version(parser: ModParserBase) -> str:
        try:
            version = parser.game_version
            return version if isinstance(version, str) else ""
        except (Exception, SystemExit):
            logger.exception("Failed to get game version")
            return ""

    def _load_metadata(self, result: ScanResult):
        if self._cancelled.is_set():
            return
        try:
            result.game_metadata = self._adapter.load_game_metadata(self._paths.with_version(result.game_version))
        except (Exception, SystemExit):
            logger.exception("Game metadata loading failed")

        total = len(result.mods)
        self.progress.emit(0, total)
        progress_step = max(1, total // 100)
        for index, mod in enumerate(result.mods, 1):
            if self._cancelled.is_set():
                return
            try:
                metadata = self._adapter.load_mod_metadata(mod)
            except (Exception, SystemExit):
                logger.exception("Mod metadata loading failed for %s", mod.id)
                metadata = None
            result.mod_metadata.append(metadata)
            if index == total or index % progress_step == 0:
                self.progress.emit(index, total)
