"""
更新服务模块
负责从静态托管检测更新、下载更新、安全安装更新
"""


import json
import hashlib
import hmac
import logging
import ntpath
import os
import re
import shutil
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, List, Optional, Tuple

from utils.app_info import get_app_info
from utils.file_utils import FileUtils, get_app_data_dir
from yh_mods_manager_sdk.enum_types import Platform

logger = logging.getLogger(__name__)


class _NoUpdateRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def _valid_update_url(url: str, channel: str) -> bool:
    if not isinstance(url, str):
        return False
    try:
        address = urllib.parse.urlsplit(url)
        if channel == "dev":
            return (address.scheme == "http" and address.hostname == "127.0.0.1"
                    and address.port is not None and address.username is None)
        return channel == "stable" and address.scheme == "https" and bool(address.hostname)
    except ValueError:
        return False


def _open_update_url(request, channel: str, *, timeout: int):
    if channel == "dev":
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoUpdateRedirect())
        return opener.open(request, timeout=timeout)
    return urllib.request.urlopen(request, timeout=timeout)


@dataclass
class UpdateInfo:
    version: str
    release_date: str
    release_notes: str
    download_url: str
    file_size: int
    file_name: str
    sha256: str = ""
    breaking_change: bool = False
    release_url: str = ""
    channel: str = "stable"


@dataclass
class ChangelogEntry:
    version: str
    date: str
    changes: List[str]


class UpdateService:
    _DOWNLOAD_DIR = ".update_temp"
    _STAGED_PREFIX = ".yhmm-update-"
    _STAGED_SUFFIX = ".exe.part"

    @staticmethod
    def _valid_sha256(value: str) -> bool:
        return isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{64}", value) is not None

    @staticmethod
    def _valid_download_name(value: str) -> bool:
        return (isinstance(value, str) and bool(value) and value not in (".", "..")
                and ntpath.basename(value) == value and "/" not in value and "\\" not in value)

    @staticmethod
    def _file_matches_sha256(path: str, expected: str) -> bool:
        if not UpdateService._valid_sha256(expected):
            return False
        digest = hashlib.sha256()
        with open(path, "rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        return hmac.compare_digest(digest.hexdigest(), expected.lower())

    def __init__(self, *, app_info=None, cache_duration: int | None = None):
        self._app_info = app_info if app_info is not None else get_app_info()
        self._channel = self._app_info.get("update_channel", "stable")
        self._cache_duration = (cache_duration if cache_duration is not None
                                else self._app_info.get("update_check_cache_seconds", 600))
        self._remote_data_cache: Optional[Tuple[float, dict]] = None

    def get_current_version(self) -> str:
        return self._app_info["current_version"]

    def get_version_check_url(self) -> str:
        if self._channel == "preview":
            return ""
        key = "dev_version_check_url" if self._channel == "dev" else "version_check_url"
        return self._app_info.get(key, "")

    def get_github_repo(self) -> str:
        return self._app_info["github_repo"]

    def get_license(self) -> str:
        return self._app_info["license"]

    def get_author(self) -> str:
        return self._app_info["author"]

    def _fetch_remote_version_info(self, use_cache: bool = True, *, raise_on_error: bool = False) -> Optional[dict]:
        if use_cache and self._remote_data_cache:
            cache_time, cached_data = self._remote_data_cache
            if time.monotonic() - cache_time < self._cache_duration:
                return cached_data

        check_url = self.get_version_check_url()
        if self._channel == "preview":
            return None
        try:
            if not _valid_update_url(check_url, self._channel):
                raise ValueError("Invalid update manifest URL")
            req = urllib.request.Request(check_url)
            req.add_header("User-Agent", "YHModsManager-Version-Checker")
            req.add_header("Cache-Control", "no-cache")

            with _open_update_url(req, self._channel, timeout=10) as response:
                data = json.loads(response.read().decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Update manifest must be a JSON object")
            if data.get("channel") != self._channel:
                raise ValueError("Update manifest belongs to another channel")

            self._remote_data_cache = (time.monotonic(), data)
            return data

        except Exception as e:
            if raise_on_error:
                raise
            logger.error(f"Failed to fetch remote version info: {e}")
            return None

    def get_changelog_entries(self, limit: int = 5) -> List[ChangelogEntry]:
        remote_data = self._fetch_remote_version_info()
        changelog = remote_data.get("changelog") if remote_data else None
        if not isinstance(changelog, list):
            return []
        entries = []
        for item in changelog:
            if not isinstance(item, dict):
                continue
            version, date, changes = item.get("version", ""), item.get("date", ""), item.get("changes", [])
            if isinstance(version, str) and isinstance(date, str) and isinstance(changes, list):
                entries.append(ChangelogEntry(version, date, [change for change in changes if isinstance(change, str)]))
        return entries[:limit]

    def check_for_updates(self, force: bool = False, *, raise_on_error: bool = False) -> Tuple[bool, Optional[UpdateInfo]]:
        data = self._fetch_remote_version_info(use_cache=not force, raise_on_error=raise_on_error)
        if data is None:
            return False, None

        try:
            latest_version = data.get("latest_version", "")
            current_version = self.get_current_version()

            if self._compare_versions(latest_version, current_version) > 0:
                breaking_change = self._is_breaking_update(data, current_version, latest_version)
                current_platform = Platform.current().value
                platforms = data.get("platforms", {})
                platform_info = platforms.get(current_platform) if isinstance(platforms, dict) else None
                if not isinstance(platform_info, dict):
                    platform_info = {}

                download_url = platform_info.get("download_url", "")
                checksum = platform_info.get("sha256", "")
                filename = platform_info.get("file_name", "")
                file_size = platform_info.get("file_size", 0)
                if not breaking_change:
                    if not download_url:
                        logger.warning("No download available for platform: %s", current_platform)
                        return False, None
                    if (not self._valid_sha256(checksum)
                            or not self._valid_download_name(filename)
                            or not _valid_update_url(download_url, self._channel)
                            or type(file_size) is not int or file_size < 0):
                        raise ValueError("Update manifest has invalid download information")

                release_url = (urllib.parse.urljoin(self.get_version_check_url(), ".")
                               if self._channel == "dev" else f"https://github.com/{self.get_github_repo()}/releases")
                return True, UpdateInfo(
                    version=latest_version,
                    release_date=data.get("release_date", ""),
                    release_notes=data.get("release_notes", ""),
                    download_url=download_url,
                    file_size=file_size,
                    file_name=filename,
                    sha256=checksum,
                    breaking_change=breaking_change,
                    release_url=release_url,
                    channel=self._channel,
                )

            return False, None

        except (AttributeError, TypeError, ValueError) as e:
            if raise_on_error:
                raise
            logger.error(f"Error checking for updates: {e}")
            return False, None

    def _is_breaking_update(self, data: dict, current: str, latest: str) -> bool:
        if self._version_parts(latest)[0] > self._version_parts(current)[0] or data.get("breaking_change") is True:
            return True
        changelog = data.get("changelog", [])
        if not isinstance(changelog, list):
            return False
        for entry in changelog:
            if isinstance(entry, dict) and entry.get("breaking_change") is True:
                version = entry.get("version")
                if (isinstance(version, str) and self._compare_versions(version, current) > 0
                        and self._compare_versions(version, latest) <= 0):
                    return True
        return False

    @staticmethod
    def _version_parts(value: str) -> List[int]:
        match = re.fullmatch(r"[vV]?([0-9]+(?:\.[0-9]+)*)", value.strip())
        return [int(part) for part in match[1].split(".")] if match else [0]

    @classmethod
    def _compare_versions(cls, v1: str, v2: str) -> int:
        parts1 = cls._version_parts(v1)
        parts2 = cls._version_parts(v2)

        max_len = max(len(parts1), len(parts2))
        parts1.extend([0] * (max_len - len(parts1)))
        parts2.extend([0] * (max_len - len(parts2)))

        for p1, p2 in zip(parts1, parts2):
            if p1 > p2:
                return 1
            elif p1 < p2:
                return -1
        return 0

    @staticmethod
    def download_update(
            update_info: UpdateInfo,
            progress_callback: Callable[[int, int], None] = None,
            *,
            cancelled: Callable[[], bool] | None = None,
    ) -> Optional[str]:
        if cancelled and cancelled():
            return None
        if update_info.breaking_change:
            logger.info("Breaking updates require manual installation")
            return None
        if (not UpdateService._valid_sha256(update_info.sha256)
                or not UpdateService._valid_download_name(update_info.file_name)
                or not _valid_update_url(update_info.download_url, update_info.channel)):
            logger.error("Invalid update metadata")
            return None

        app_dir = get_app_data_dir()
        update_temp_dir = os.path.join(app_dir, UpdateService._DOWNLOAD_DIR)
        download_path = os.path.join(update_temp_dir, update_info.file_name)
        partial_path = None

        try:
            if not FileUtils.is_unredirected(Path(update_temp_dir)):
                raise OSError("Update cache directory is redirected")
            os.makedirs(update_temp_dir, exist_ok=True)
            req = urllib.request.Request(update_info.download_url)
            req.add_header("User-Agent", "YHModsManager-Update-Downloader")

            with _open_update_url(req, update_info.channel, timeout=60) as response:
                if not _valid_update_url(response.geturl(), update_info.channel):
                    raise ValueError("Update download redirected outside its channel")
                total_size = int(response.headers.get("Content-Length", update_info.file_size))
                downloaded = 0
                chunk_size = 8192
                digest = hashlib.sha256()

                with tempfile.NamedTemporaryFile(mode="wb", dir=update_temp_dir, prefix="download_",
                                                 suffix=".part", delete=False) as f:
                    partial_path = f.name
                    while not (cancelled and cancelled()):
                        chunk = response.read(chunk_size)
                        if not chunk or (cancelled and cancelled()):
                            break
                        f.write(chunk)
                        digest.update(chunk)
                        downloaded += len(chunk)
                        if progress_callback:
                            progress_callback(downloaded, total_size)

            if cancelled and cancelled():
                return None
            if not hmac.compare_digest(digest.hexdigest(), update_info.sha256.lower()):
                raise ValueError("Update SHA-256 mismatch")
            os.replace(partial_path, download_path)
            partial_path = None
            return download_path

        except Exception as e:
            logger.error(f"Failed to download update: {e}")
            return None
        finally:
            if partial_path:
                try:
                    os.remove(partial_path)
                except FileNotFoundError:
                    pass
                except OSError:
                    logger.warning("Could not remove partial update download %s", partial_path, exc_info=True)


    def install_update(self, download_path: str, expected_sha256: str = "") -> Tuple[bool, str]:
        if not os.path.exists(download_path):
            return False, "Download file not found"
        try:
            matches = self._file_matches_sha256(download_path, expected_sha256)
        except OSError as e:
            return False, f"Cannot read update package: {e}"
        if not matches:
            return False, "Update SHA-256 missing or mismatch"

        platform_obj = Platform.current()
        if not platform_obj.is_windows():
            return False, "update_platform_unsupported"

        staged = None
        try:
            app_dir = Path(get_app_data_dir()).resolve()
            current_exe = self._get_current_exe_path()
            if not current_exe:
                return False, "Cannot determine current executable path"
            current = Path(os.path.abspath(current_exe))
            if current.parent != app_dir or not FileUtils.is_unredirected(current) or not current.is_file():
                return False, "Update target is not a local installed executable"

            with zipfile.ZipFile(download_path) as archive:
                executables = [
                    entry for entry in archive.infolist()
                    if not entry.is_dir() and PurePosixPath(entry.filename).suffix.casefold() == ".exe"
                ]
                matches = [entry for entry in executables
                           if PurePosixPath(entry.filename).name.casefold() == current.name.casefold()]
                candidates = matches or executables
                if len(candidates) != 1:
                    return False, "Update package must identify exactly one executable"
                with archive.open(candidates[0]) as source, tempfile.NamedTemporaryFile(
                    dir=app_dir, prefix=self._STAGED_PREFIX, suffix=self._STAGED_SUFFIX, delete=False,
                ) as destination:
                    staged = Path(destination.name)
                    shutil.copyfileobj(source, destination)
                    destination.flush()
                    os.fsync(destination.fileno())

            if not self._is_windows_executable(staged):
                return False, "The update does not contain a valid Windows executable"
            self._create_windows_update_script(staged, current, app_dir, Path(download_path))
            staged = None
            return True, "Update prepared. Restart required."

        except Exception as e:
            logger.error(f"Failed to prepare update: {e}")
            return False, str(e)
        finally:
            if staged is not None:
                try:
                    staged.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Could not remove incomplete staged update %s", staged, exc_info=True)

    @staticmethod
    def _is_windows_executable(path: Path) -> bool:
        import ctypes
        from ctypes import wintypes

        if os.name != "nt":
            return False
        check = ctypes.WinDLL("kernel32", use_last_error=True).GetBinaryTypeW
        check.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD))
        check.restype = wintypes.BOOL
        binary_type = wintypes.DWORD()
        # Win32 and Win64 application types. DOS, DLLs, and invalid files cannot replace the manager.
        return bool(check(str(path), ctypes.byref(binary_type))) and binary_type.value in (0, 6)

    @staticmethod
    def _get_current_exe_path() -> Optional[str]:
        import sys
        if getattr(sys, 'frozen', False):
            return sys.executable
        return None

    @staticmethod
    def _escape_batch_path(path: str) -> str:
        """转义批处理文件中的路径特殊字符

        将 % 转义为 %%，防止批处理将其解释为变量。
        路径已用双引号包裹，无需额外处理 &, |, <, > 等字符。
        """
        return path.replace("%", "%%")

    @staticmethod
    def _create_windows_update_script(staged: Path, current: Path, app_dir: Path, download_path: Path) -> str:
        marker = app_dir / ".update_complete"
        helper = app_dir / "update_helper.bat"
        backup = current.with_name(current.name + ".bak")
        for path in (marker, helper, backup):
            if FileUtils.is_link(path) or (path.exists() and (not path.is_file() or path.stat().st_nlink > 1)):
                raise OSError(f"Update path is occupied by a directory or link: {path.name}")

        escaped_current_exe = UpdateService._escape_batch_path(str(current))
        escaped_marker = UpdateService._escape_batch_path(str(marker))
        staged_exe = UpdateService._escape_batch_path(str(staged))
        staged_marker = f"{staged_exe}.status"
        package = Path(os.path.abspath(download_path))
        cache_dir = app_dir / UpdateService._DOWNLOAD_DIR
        download_cleanup = ""
        if package.parent == cache_dir and FileUtils.is_unredirected(cache_dir) and not FileUtils.is_link(package):
            escaped_package = UpdateService._escape_batch_path(str(package))
            download_cleanup = f'if not exist "{escaped_package}\\*" del /f /q "{escaped_package}" 2>nul\n'

        bat_content = f'''@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul 2>&1
title Updating

echo ========================================
echo           Updating...
echo ========================================
echo.

echo [1/2] Replacing executable...
if not exist "{escaped_current_exe}" goto recover
if exist "{escaped_current_exe}\\*" goto failed
if not exist "{staged_exe}" goto failed
if exist "{staged_exe}\\*" goto failed
if exist "{escaped_current_exe}.bak\\*" goto failed
if exist "{escaped_current_exe}.bak" del /f /q "{escaped_current_exe}.bak" 2>nul
if exist "{escaped_current_exe}.bak" goto failed
move /y "{escaped_current_exe}" "{escaped_current_exe}.bak" >nul 2>&1
if errorlevel 1 goto failed
move /y "{staged_exe}" "{escaped_current_exe}" >nul 2>&1
if errorlevel 1 goto rollback
if not exist "{escaped_current_exe}" goto rollback

{download_cleanup}set "update_status=completed"

echo.
echo ========================================
echo           Update complete!
echo ========================================

goto report

:rollback
if exist "{escaped_current_exe}\\*" goto failed
move /y "{escaped_current_exe}.bak" "{escaped_current_exe}" >nul 2>&1
goto failed
:recover
if exist "{escaped_current_exe}.bak\\*" goto failed
if exist "{escaped_current_exe}.bak" move /y "{escaped_current_exe}.bak" "{escaped_current_exe}" >nul 2>&1
:failed
if not exist "{staged_exe}\\*" del /f /q "{staged_exe}" 2>nul
set "update_status=failed"
echo Update failed.
:report
if exist "{escaped_marker}\\*" goto finish
echo %update_status% > "{staged_marker}"
move /y "{staged_marker}" "{escaped_marker}" >nul 2>&1
:finish
if not exist "{escaped_current_exe}" exit /b 1
(goto) 2>nul & del /f /q "%~f0"
'''
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=app_dir, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(bat_content)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(helper)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return str(helper)

    @staticmethod
    def execute_update_restart():
        import subprocess

        platform_obj = Platform.current()
        app_dir = get_app_data_dir()

        if platform_obj.is_windows():
            bat_path = os.path.join(app_dir, "update_helper.bat")
            if os.path.isfile(bat_path) and FileUtils.is_unredirected(Path(bat_path)):
                try:
                    subprocess.Popen(
                        ["cmd", "/d", "/c", bat_path],
                        creationflags=subprocess.CREATE_NEW_CONSOLE
                    )
                    return True
                except OSError as e:
                    logger.error(f"Failed to start update helper: {e}")
        return False

    @staticmethod
    def consume_update_marker() -> Optional[str]:
        app_dir = get_app_data_dir()
        marker_file = os.path.join(app_dir, ".update_complete")

        if os.path.isfile(marker_file) and FileUtils.is_unredirected(Path(marker_file)):
            try:
                with open(marker_file, "r", encoding="utf-8") as f:
                    content = f.read().strip()
                os.remove(marker_file)
                return content
            except Exception as e:
                logger.error(f"Failed to read update complete marker: {e}")
        return None

_update_service: Optional[UpdateService] = None


def get_update_service() -> UpdateService:
    global _update_service
    if _update_service is None:
        _update_service = UpdateService()
    return _update_service
