"""
Steam创意工坊服务模块
提供Steam Web API调用功能，用于获取创意工坊Mod的更新信息
"""

import json
import logging
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Callable, Dict, List, Optional

from core.json_serializer import get_json_manager

logger = logging.getLogger(__name__)


@dataclass
class SteamModInfo:
    """Steam 创意工坊 Mod 信息。"""
    workshop_id: str
    title: str = ""
    update_time: Optional[datetime] = None
    file_size: int = 0
    subscriptions: int = 0
    favorited: int = 0
    creator: str = ""
    tags: List[str] = field(default_factory=list)


def _encode_cache_entry(info: SteamModInfo) -> dict:
    data = asdict(info)
    data["update_time"] = info.update_time.isoformat() if info.update_time else None
    return data


def _decode_cache_entry(workshop_id: str, data: dict) -> SteamModInfo:
    update_time = None
    if data.get("update_time"):
        try:
            update_time = datetime.fromisoformat(data["update_time"])
        except (ValueError, TypeError) as error:
            logger.warning("Failed to read Steam update time for %s: %s", workshop_id, error)
    return SteamModInfo(
        workshop_id=data.get("workshop_id", workshop_id),
        title=data.get("title", ""),
        update_time=update_time,
        file_size=data.get("file_size", 0),
        subscriptions=data.get("subscriptions", 0),
        favorited=data.get("favorited", 0),
        creator=data.get("creator", ""),
        tags=data.get("tags", []),
    )


class SteamAPIService:
    """Steam API服务
    
    使用Steam Web API获取创意工坊Mod信息
    API文档: https://partner.steamgames.com/doc/webapi/ISteamRemoteStorage
    """

    API_URL = "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
    BATCH_SIZE = 100
    TIMEOUT = 10
    MAX_CONSECUTIVE_FAILURES = 2
    CACHE_TTL_SECONDS = 24 * 60 * 60  # 24小时

    def __init__(self, cache_dir: str = None):
        self._cache: Dict[str, SteamModInfo] = {}
        self._cache_timestamps: Dict[str, float] = {}
        self._cache_file = None
        self._json_manager = None

        if cache_dir:
            self._json_manager = get_json_manager()
            self._cache_file = os.path.join(cache_dir, "steam_cache.json")
            self._load_cache()

    def _load_cache(self):
        if not self._cache_file or not os.path.exists(self._cache_file):
            return

        data = self._json_manager.load_from_file(self._cache_file)
        if not isinstance(data, dict):
            return
        entries = data.get("entries")
        timestamps = data.get("timestamps")
        if not isinstance(entries, dict) or not isinstance(timestamps, dict):
            return
        cutoff = time.time() - self.CACHE_TTL_SECONDS
        for workshop_id, entry in entries.items():
            if not isinstance(entry, dict):
                continue
            try:
                timestamp = float(timestamps[workshop_id])
            except (KeyError, ValueError, TypeError, OverflowError):
                continue
            if math.isfinite(timestamp) and timestamp >= cutoff:
                self._cache[workshop_id] = _decode_cache_entry(workshop_id, entry)
                self._cache_timestamps[workshop_id] = timestamp

    def _save_cache(self):
        if not self._cache_file or not self._json_manager:
            return

        try:
            cache_data = {
                "entries": {
                    wid: _encode_cache_entry(info)
                    for wid, info in self._cache.items()
                },
                "timestamps": {
                    wid: ts for wid, ts in self._cache_timestamps.items()
                },
            }
            self._json_manager.save_to_file(cache_data, self._cache_file)
        except Exception as e:
            logger.error(f"Failed to save cache: {e}")

    def _evict_expired(self):
        cutoff = time.time() - self.CACHE_TTL_SECONDS
        expired = [wid for wid in self._cache if self._cache_timestamps.get(wid, 0) < cutoff]
        for wid in expired:
            del self._cache[wid]
            self._cache_timestamps.pop(wid, None)
        if expired:
            logger.debug(f"Evicted {len(expired)} expired cache entries")

    def fetch_mod_info(
        self, workshop_ids: List[str], *, force: bool = False, cancelled: Callable[[], bool] | None = None,
    ) -> Dict[str, SteamModInfo]:
        """获取创意工坊Mod信息

        Args:
            workshop_ids: 创意工坊ID列表
            force: 请求最新数据，获取失败时保留仍有效的缓存

        Returns:
            workshop_id -> SteamModInfo 的映射
        """
        if not workshop_ids:
            return {}

        self._evict_expired()
        results = {}
        request_ids = []

        for wid in dict.fromkeys(workshop_ids):
            if wid in self._cache:
                results[wid] = self._cache[wid]
            if force or wid not in self._cache:
                request_ids.append(wid)

        fetched = self._fetch_from_api(request_ids, cancelled=cancelled) if request_ids else {}
        if fetched:
            results.update(fetched)
            self._cache.update(fetched)
            self._cache_timestamps.update(dict.fromkeys(fetched, time.time()))
            self._save_cache()

        return results

    def _fetch_from_api(
        self, workshop_ids: List[str], cancelled: Callable[[], bool] | None = None,
    ) -> Dict[str, SteamModInfo]:
        """从Steam API获取Mod信息"""
        results = {}
        failures = 0

        for i in range(0, len(workshop_ids), self.BATCH_SIZE):
            if cancelled is not None and cancelled():
                break
            batch = workshop_ids[i:i + self.BATCH_SIZE]
            batch_results = self._fetch_batch(batch)
            if batch_results is None:
                failures += 1
                if failures >= self.MAX_CONSECUTIVE_FAILURES:
                    break
            else:
                failures = 0
                results.update(batch_results)

        return results

    def _fetch_batch(self, workshop_ids: List[str]) -> Dict[str, SteamModInfo] | None:
        """Return None on a transport failure, or a result that may legitimately be empty."""
        if not workshop_ids:
            return {}

        post_data = {"itemcount": len(workshop_ids)}
        for i, wid in enumerate(workshop_ids):
            post_data[f"publishedfileids[{i}]"] = wid

        encoded_data = urllib.parse.urlencode(post_data).encode("utf-8")

        request = urllib.request.Request(
            self.API_URL,
            data=encoded_data,
            method="POST"
        )
        request.add_header("Content-Type", "application/x-www-form-urlencoded")

        try:
            with urllib.request.urlopen(request, timeout=self.TIMEOUT) as response:
                response_data = json.loads(response.read().decode("utf-8"))
                return self._parse_response(response_data)
        except urllib.error.HTTPError as e:
            logger.error(f"HTTP error: {e.code} {e.reason}")
            return None if e.code in (408, 429) or e.code >= 500 else {}
        except OSError as e:
            logger.error(f"Network error: {e}")
            return None
        except json.JSONDecodeError as e:
            logger.error(f"JSON decode error: {e}")
            return {}
        except Exception as e:
            logger.error(f"Unexpected error: {e}")
            return {}

    @staticmethod
    def _parse_response(response_data: dict) -> Dict[str, SteamModInfo]:
        """解析Steam API响应"""
        results = {}

        response = response_data.get("response") if isinstance(response_data, dict) else None
        published_file_details = response.get("publishedfiledetails") if isinstance(response, dict) else None
        if not isinstance(published_file_details, list):
            return results

        for item in published_file_details:
            if not isinstance(item, dict):
                continue
            workshop_id = item.get("publishedfileid", "")
            if not isinstance(workshop_id, str) or not workshop_id:
                continue

            result = item.get("result", 0)
            if result != 1:
                continue

            update_timestamp = item.get("time_updated", 0)
            try:
                update_time = datetime.fromtimestamp(update_timestamp) if update_timestamp else None
            except (OverflowError, ValueError, OSError, TypeError):
                update_time = None

            tags = []
            raw_tags = item.get("tags")
            if isinstance(raw_tags, list):
                tags = [tag["tag"] for tag in raw_tags if isinstance(tag, dict)
                        and isinstance(tag.get("tag"), str) and tag["tag"]]

            info = SteamModInfo(
                workshop_id=workshop_id,
                title=item.get("title", ""),
                update_time=update_time,
                file_size=item.get("file_size", 0),
                subscriptions=item.get("subscriptions", 0),
                favorited=item.get("favorited", 0),
                creator=item.get("creator", ""),
                tags=tags
            )
            results[workshop_id] = info

        return results

def create_steam_service(cache_dir: str = None) -> SteamAPIService:
    """创建Steam API服务实例
    
    Args:
        cache_dir: 缓存目录路径
        
    Returns:
        SteamAPIService实例
    """
    return SteamAPIService(cache_dir)
