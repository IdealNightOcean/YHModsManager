import base64
import json
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from core.config_manager import ConfigManager
from core.serializers import ModCustomMetaSerializer
from core.user_config_manager import UserConfigManager
from utils.file_utils import FileUtils
from utils.profile_serializer import ProfileSerializer

class _BackupJsonReader:
    """Stream the two object levels of a backup, using JSONDecoder for each value."""

    _CHUNK = 1024 * 1024

    def __init__(self, source):
        self._source = source
        self._decoder = json.JSONDecoder()
        self._buffer = ""
        self._offset = 0

    def _peek(self) -> str:
        while True:
            while self._offset < len(self._buffer):
                char = self._buffer[self._offset]
                if char not in " \t\r\n":
                    return char
                self._offset += 1
            self._buffer = self._source.read(self._CHUNK)
            self._offset = 0
            if not self._buffer:
                return ""

    def _take(self, expected: str):
        if self._peek() != expected:
            raise ValueError(f"Invalid backup JSON: expected {expected!r}.")
        self._offset += 1

    def members(self):
        self._take("{")
        if self._peek() != "}":
            while True:
                if self._peek() != '"':
                    raise ValueError("Invalid backup JSON: expected an object key.")
                name = self.value()
                self._take(":")
                yield name
                if self._peek() == "}":
                    break
                self._take(",")
        self._take("}")

    def value(self):
        self._peek()
        if self._offset > self._CHUNK:
            self._buffer = self._buffer[self._offset:]
            self._offset = 0
        read_size = self._CHUNK
        while True:
            try:
                value, end = self._decoder.raw_decode(self._buffer, self._offset)
            except json.JSONDecodeError as error:
                if (error.pos < len(self._buffer) - len("-Infinity")
                        and not error.msg.startswith("Unterminated string")):
                    raise
                problem = error
            else:
                # A number can be split across reads even when its prefix decodes.
                if not isinstance(value, (int, float)) or type(value) is bool:
                    self._offset = end
                    return value
                if end < len(self._buffer) and self._buffer[end] not in ".eE":
                    self._offset = end
                    return value
                problem = None
            more = self._source.read(read_size)
            if not more:
                if problem is not None:
                    raise problem
                self._offset = end
                return value
            self._buffer = self._buffer[self._offset:] + more
            self._offset = 0
            read_size *= 2

    def finish(self):
        if self._peek():
            raise ValueError("Unexpected text after the backup JSON.")


@dataclass(frozen=True)
class BackupChange:
    name: str
    previous: bytes | None
    data: dict
    status: str


class ManagerBackup:
    FORMAT = "yhmods-manager-backup"
    VERSION = 1
    PATH_FIELDS = tuple(key for key in ConfigManager.DEFAULT_GAME_SETTINGS if key.endswith("_path"))

    def __init__(self, config_dir, game_data_dir):
        self._config_dir = Path(config_dir)
        self._games_dir = Path(game_data_dir)
        self._journal = self._config_dir / ConfigManager.BACKUP_RESTORE_JOURNAL

    @staticmethod
    def _component(value: str) -> bool:
        return (bool(value) and value not in (".", "..") and not value.endswith((" ", "."))
                and not any(char in '<>:"\\|?*' or ord(char) < 32 for char in value)
                and not PureWindowsPath(value).is_reserved())

    def _destination(self, name: str) -> Path:
        parts = name.split("/")
        if not all(self._component(part) for part in parts) or not parts[-1].endswith(".json"):
            raise ValueError(f"Invalid backup path: {name}")
        if len(parts) == 2 and parts[0] == "config" and parts[1] in (
            ConfigManager.APP_SETTINGS_FILE, UserConfigManager.CONFIG_FILE,
        ):
            root = self._config_dir
        elif len(parts) == 3 and parts[:2] == ["config", "plugins"]:
            root = self._config_dir
        elif parts[0] == "games":
            if len(parts) == 3 and parts[2] in (ConfigManager.GAME_SETTINGS_FILE, ConfigManager.METADATA_FILE):
                root = self._games_dir
            elif len(parts) == 4 and parts[2] in (ConfigManager.PROFILES_DIR, ConfigManager.PROFILE_HISTORY_DIR):
                root = self._games_dir
            else:
                raise ValueError(f"Invalid game backup path: {name}")
        else:
            raise ValueError(f"Invalid backup path: {name}")

        target = root
        for part in ("", *parts[1:]):
            target /= part
            if target.is_symlink() or target.is_junction():
                raise ValueError(f"Backup path points to a link: {name}")
        return target

    def _file_names(self):
        for filename in (ConfigManager.APP_SETTINGS_FILE, UserConfigManager.CONFIG_FILE):
            yield f"config/{filename}"
        for path in sorted((self._config_dir / "plugins").glob("*.json")):
            yield f"config/plugins/{path.name}"
        for game in sorted(self._games_dir.iterdir()) if self._games_dir.is_dir() else ():
            if not game.is_dir() or game.is_symlink() or game.is_junction():
                continue
            for filename in (ConfigManager.GAME_SETTINGS_FILE, ConfigManager.METADATA_FILE):
                yield f"games/{game.name}/{filename}"
            for folder in (ConfigManager.PROFILES_DIR, ConfigManager.PROFILE_HISTORY_DIR):
                for path in sorted((game / folder).glob("*.json")):
                    yield f"games/{game.name}/{folder}/{path.name}"

    @staticmethod
    def plugin_versions(loader) -> dict:
        return {loader.package_key(kind, path): {"id": info.plugin_id, "version": info.plugin_version}
                for kind, path, info in loader.get_package_inventory(include_pending=False) if info is not None}

    @staticmethod
    def _json_bytes(data):
        return json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")

    @staticmethod
    def _write(path: Path, data: bytes):
        FileUtils.write_bytes_atomically(path, (data,))

    def _json_members(self, records):
        for index, (name, data) in enumerate(records):
            prefix = b",\n" if index else b"\n"
            yield prefix + self._json_bytes(name) + b": "
            yield self._json_bytes(data)

    def export(self, path: Path, plugins: dict):
        destination = path.resolve()
        if destination == self._journal.resolve():
            raise ValueError("The backup destination is reserved for restore recovery.")
        if not ConfigManager.can_write_export_at(path, self._config_dir, self._games_dir):
            raise ValueError("The backup destination must be a JSON file outside managed data and without redirection.")
        self._validate_plugins(plugins)
        FileUtils.write_bytes_atomically(path, self._export_chunks(destination, plugins))

    def _export_chunks(self, destination: Path, plugins: dict):
        yield b'{\n"format": ' + self._json_bytes(self.FORMAT)
        yield b',\n"version": ' + self._json_bytes(self.VERSION)
        yield b',\n"files": {'
        yield from self._json_members(self._export_records(destination))
        yield b'\n},\n"plugins": '
        yield self._json_bytes(plugins)
        yield b"\n}\n"

    def _export_records(self, destination: Path):
        names = set()
        for name in self._file_names():
            source = self._destination(name)
            if source.resolve() == destination:
                raise ValueError("The backup destination is a managed data file.")
            if source.is_file():
                data = json.loads(source.read_text(encoding="utf-8-sig"))
                self._validate_record(name, data, names)
                yield name, data

    def read_preview(self, path: Path, *, overwrite: bool) -> tuple[list[BackupChange], dict]:
        changes = []
        header = {}
        with path.open(encoding="utf-8-sig") as source:
            reader = _BackupJsonReader(source)
            for name in reader.members():
                if name in header:
                    raise ValueError(f"Duplicate backup field: {name}")
                if name == "files":
                    header[name] = {}
                    seen = set()
                    for record in reader.members():
                        destination = self._destination(record)
                        data = reader.value()
                        self._validate_record(record, data, seen)
                        changes.append(self._preview_file(record, destination, data, overwrite))
                else:
                    header[name] = reader.value()
            reader.finish()
        self._validate_header(header)
        self._validate_plugins(header["plugins"])
        return changes, header["plugins"]

    @classmethod
    def _validate_header(cls, payload):
        if (not isinstance(payload, dict) or payload.get("format") != cls.FORMAT
                or type(payload.get("version")) is not int or payload["version"] != cls.VERSION
                or not isinstance(payload.get("files"), dict) or not isinstance(payload.get("plugins"), dict)):
            raise ValueError("Unsupported manager backup format.")

    def _validate_record(self, name: str, data, names: set[str]):
        key = name.casefold()
        if not isinstance(data, dict) or key in names:
            raise ValueError(f"Invalid or duplicate backup record: {name}")
        names.add(key)
        parts = name.split("/")
        if parts[0] == "games":
            self._validate_game_record(parts, data)
        elif name == f"config/{ConfigManager.APP_SETTINGS_FILE}":
            self._validate_settings(data, ConfigManager.DEFAULT_UI_SETTINGS)
        elif name == f"config/{UserConfigManager.CONFIG_FILE}":
            for field in ("tags", "colors"):
                entries = data.get(field, [])
                if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
                    raise ValueError(f"Invalid user settings: {field}")
            if not isinstance(data.get("custom_tag_colors", {}), dict):
                raise ValueError("Invalid custom tag colors.")

    @staticmethod
    def _validate_plugins(plugins: dict):
        if not isinstance(plugins, dict):
            raise ValueError("Invalid plugin version inventory.")
        for name, plugin in plugins.items():
            if not isinstance(plugin, dict) or not all(isinstance(plugin.get(key), str) for key in ("id", "version")):
                raise ValueError(f"Invalid plugin version record: {name}")

    def _validate_game_record(self, path: list[str], data: dict):
        if len(path) == 4:
            try:
                if path[2] == ConfigManager.PROFILE_HISTORY_DIR:
                    if not all(isinstance(data.get(key), str) for key in ("name", "reason", "created_at")):
                        raise ValueError("Invalid profile checkpoint fields")
                    profile = ProfileSerializer.deserialize(data.get("profile"))
                else:
                    _, profile = ProfileSerializer.deserialize_saved(data)
            except ValueError as error:
                raise ValueError(f"{'/'.join(path)}: {error}") from error
            if profile.game_id and profile.game_id != path[1]:
                raise ValueError(f"Profile belongs to another game: {path[-1]}")
        elif path[2] == ConfigManager.GAME_SETTINGS_FILE:
            self._validate_settings(data, ConfigManager.DEFAULT_GAME_SETTINGS)
            custom = data.get("custom_paths", {})
            if not isinstance(custom, dict) or any(not isinstance(value, str) for value in custom.values()):
                raise ValueError(f"Invalid custom game paths: {path[1]}")
        else:
            for mod_id, entry in data.items():
                fields = ModCustomMetaSerializer.parse_fields(entry)
                if fields is None:
                    raise ValueError(f"Invalid Mod metadata in {'/'.join(path)}: {mod_id}")
                data[mod_id] = fields

    @staticmethod
    def _validate_settings(data: dict, defaults: dict):
        for field, default in defaults.items():
            if field in data and type(data[field]) is not type(default):
                raise ValueError(f"Invalid setting: {field}")

    def _preview_file(self, name: str, destination: Path, data: dict, overwrite: bool) -> BackupChange:
        previous = self._read_existing(destination)
        if previous is None:
            status = "new"
        elif self._same_json(previous, data):
            status = "same"
        else:
            status = "replace" if overwrite else "keep"
        return BackupChange(name, previous if status == "replace" else None, data, status)

    @staticmethod
    def _same_json(previous: bytes, data: dict) -> bool:
        try:
            return json.loads(previous.decode("utf-8-sig")) == data
        except (UnicodeError, ValueError):
            return False

    @staticmethod
    def _read_existing(path: Path) -> bytes | None:
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None

    def restore(self, changes: list[BackupChange]):
        pending = [change for change in changes if change.status in ("new", "replace")]
        if not pending:
            return
        if self._journal.exists():
            raise OSError("An interrupted backup restore must be recovered first.")
        writes = []
        for change in pending:
            destination = self._destination(change.name)
            if self._read_existing(destination) != change.previous:
                raise OSError(f"Data changed since preview: {change.name}")
            writes.append((destination, self._json_bytes(change.data)))
        FileUtils.write_bytes_atomically(self._journal, self._journal_chunks(pending))
        try:
            for destination, data in writes:
                self._write(destination, data)
            self._journal.unlink()
        except (OSError, ValueError):
            self.recover_interrupted()
            raise

    def _journal_chunks(self, pending: list[BackupChange]):
        yield b"{"
        records = ((change.name, base64.b64encode(change.previous).decode("ascii")
                    if change.previous is not None else None) for change in pending)
        yield from self._json_members(records)
        yield b"\n}\n"

    def recover_interrupted(self):
        if not self._journal.exists():
            return
        journal = json.loads(self._journal.read_text(encoding="utf-8"))
        if not isinstance(journal, dict):
            raise ValueError("Invalid backup restore journal.")
        originals = [(self._destination(name), base64.b64decode(value, validate=True) if value is not None else None)
                     for name, value in journal.items()]
        for path, content in originals:
            if self._read_existing(path) == content:
                continue
            if content is None:
                path.unlink(missing_ok=True)
            else:
                self._write(path, content)
        self._journal.unlink()
