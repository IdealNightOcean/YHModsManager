"""Evaluate plugin predicates against detached mod data."""

import logging
from collections.abc import Callable

from yh_mods_manager_sdk import Mod

from .mod_copy import copy_mod

logger = logging.getLogger(__name__)


def matches_mod_condition(
    mod: Mod, condition: Callable[[Mod], bool], plugin_id: str, rule_id: str,
) -> bool:
    try:
        return bool(condition(copy_mod(mod)))
    except (Exception, SystemExit):
        logger.exception("Plugin rule %s:%s failed for mod %s", plugin_id, rule_id, mod.id)
        return False
