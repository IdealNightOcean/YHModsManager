"""Read JSON files and write JSON objects atomically."""

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class JsonSerializeManager:
    def save_to_file(self, data: dict, filepath: str, *, overwrite: bool = True) -> bool:
        temporary_path = None
        try:
            path = Path(filepath)
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object")
            path.parent.mkdir(parents=True, exist_ok=True)

            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix=f".{path.name}.", suffix=".tmp", delete=False) as f:
                temporary_path = f.name
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())

            if overwrite:
                os.replace(temporary_path, path)
                temporary_path = None
            elif os.name == "nt":
                os.rename(temporary_path, path)
                temporary_path = None
            else:
                os.link(temporary_path, path)

            logger.debug(f"Successfully saved data to: {filepath}")
            return True

        except OSError as e:
            logger.error(f"Failed to save file {filepath}: {e}")
            return False
        except ValueError as e:
            logger.error(f"Serialization error for {filepath}: {e}")
            return False
        except Exception as e:
            logger.error(f"Unexpected error saving {filepath}: {e}")
            return False
        finally:
            if temporary_path and os.path.exists(temporary_path):
                try:
                    os.remove(temporary_path)
                except OSError:
                    logger.warning(f"Failed to remove temporary file {temporary_path}")

    def load_from_file(self, filepath: str, *, default: Any = None) -> Any:
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            logger.debug(f"File not found: {filepath}, returning default")
            return default
        except json.JSONDecodeError as e:
            logger.error(f"JSON decode error in {filepath}: {e}")
            return default
        except OSError as e:
            logger.error(f"Failed to load file {filepath}: {e}")
            return default
        except ValueError as e:
            logger.error(f"Deserialization error for {filepath}: {e}")
            return default
        except Exception as e:
            logger.error(f"Unexpected error loading {filepath}: {e}")
            return default

    def load_with_defaults(self, filepath: str, defaults: dict) -> dict:
        loaded = self.load_from_file(filepath, default={})
        if not isinstance(loaded, dict):
            logger.warning("Expected a JSON object in %s", filepath)
            loaded = {}
        return {**defaults, **loaded}


_json_manager = JsonSerializeManager()


def get_json_manager() -> JsonSerializeManager:
    return _json_manager
