import logging
import re
from typing import Dict

from yh_mods_manager_sdk import SearchField, Mod, ModIssueStatus
from yh_mods_manager_sdk.enum_extension import get_issue_extension

logger = logging.getLogger(__name__)


class StructuredSearchParser:
    """结构化搜索解析器，支持 @key=value 语法"""

    FIELD_PATTERN = re.compile(r'@(\w+)=([^\s@]+)')

    def __init__(self, user_config=None):
        self.user_config = user_config

    def _normalize_tag(self, tag_value: str) -> str:
        if self.user_config is None:
            return tag_value

        from ui.i18n import tr

        tags = self.user_config.get_enabled_tags()
        value = tag_value.lower()
        for tag in tags:
            if tag.name.lower() == value:
                return tag.name
        return next((tag.name for tag in reversed(tags) if tr(tag.name).lower() == value), tag_value)

    def parse(self, search_text: str) -> dict:
        if not search_text:
            return {'text': '', 'filters': {}}

        filters = {}
        enum_extension = get_issue_extension()
        for key, value in self.FIELD_PATTERN.findall(search_text):
            field = enum_extension.from_string_search_field(key)
            if field is None:
                logger.debug("Invalid search field '%s'", key)
                continue

            if field == SearchField.TAG:
                value = self._normalize_tag(value)
            filters[field] = value.lower()

        return {
            'text': self.FIELD_PATTERN.sub('', search_text).strip().lower(),
            'filters': filters,
        }

    @staticmethod
    def matches(mod: 'Mod', parsed: dict) -> bool:
        text = parsed['text']
        filters: Dict[SearchField, str] = parsed['filters']

        if text:
            text_match = (
                    text in mod.name.lower() or
                    text in mod.display_name.lower()
            )
            if not text_match:
                return False

        for field, value_lower in filters.items():
            match field:
                case SearchField.TAG:
                    if not (any(value_lower in t for t in mod.official_tags_lower)
                            or any(value_lower in t for t in mod.tags_lower)):
                        return False
                case SearchField.AUTHOR:
                    if not mod.authors_lower or not any(value_lower in a for a in mod.authors_lower):
                        return False
                case SearchField.NAME:
                    if value_lower not in mod.name.lower():
                        return False
                case SearchField.ID:
                    if value_lower not in mod.original_id.lower():
                        return False
                case SearchField.ISSUE:
                    if not mod.issue_status or mod.issue_status == ModIssueStatus.NORMAL:
                        return False
                    target_issue = get_issue_extension().from_string_issue(value_lower)
                    if not target_issue or not mod.has_visible_issue(target_issue):
                        return False
                case SearchField.WORKSHOPID:
                    if not mod.source.item_id or value_lower not in mod.source.item_id:
                        return False
                case SearchField.COLOR:
                    if not mod.custom_color or value_lower not in mod.custom_color.lower():
                        return False
                case SearchField.Description:
                    if not mod.description_lower or value_lower not in mod.description_lower:
                        return False
                case SearchField.NOTE:
                    if not mod.note_lower or value_lower not in mod.note_lower:
                        return False

        return True
