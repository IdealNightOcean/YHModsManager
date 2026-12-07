import logging
from datetime import datetime
from pathlib import Path

from core.json_serializer import get_json_manager

logger = logging.getLogger(__name__)


class PluginDiagnostics:
    def __init__(self, config_dir: str):
        self._path = Path(config_dir) / "plugin_diagnostics.json"
        self._json = get_json_manager()

    def read(self) -> dict:
        data = self._json.load_from_file(str(self._path), default={})
        return data if isinstance(data, dict) else {}

    def mark(self, key: str, stage: str, status: str, message: str):
        data = self.read()
        stages = data.get(key)
        if not isinstance(stages, dict):
            stages = {}
        stages[stage] = {
            "status": status, "message": message, "time": datetime.now().isoformat(timespec="seconds"),
        }
        data[key] = stages
        if not self._json.save_to_file(data, str(self._path)):
            logger.warning("Could not record plugin diagnostics for %s", key)
