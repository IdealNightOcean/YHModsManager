"""Evaluate plugin highlight rules in descending priority order."""

from collections.abc import Callable
from dataclasses import asdict, dataclass

from yh_mods_manager_sdk import Mod

from .plugin_mod_rules import matches_mod_condition


@dataclass
class HighlightRule:
    rule_id: str
    plugin_id: str
    condition: Callable[[Mod], bool]
    background_color: str
    border_color: str | None
    priority: int
    enabled: bool = True


@dataclass
class HighlightResult:
    background_color: str
    border_color: str | None = None
    rule_id: str | None = None
    plugin_id: str | None = None


class HighlightRuleManager:
    def __init__(self):
        self._rules: dict[tuple[str, str], HighlightRule] = {}
        self._sorted_rules: tuple[HighlightRule, ...] = ()

    def register_rule(
        self, rule_id: str, plugin_id: str, condition: Callable[[Mod], bool],
        background_color: str, border_color: str | None = None, priority: int = 0, description: str = "",
    ) -> bool:
        key = plugin_id, rule_id
        if key in self._rules:
            return False
        self._rules[key] = HighlightRule(rule_id, plugin_id, condition, background_color, border_color, priority)
        self._sort_rules()
        return True

    def unregister_rule(self, rule_id: str, plugin_id: str) -> bool:
        if self._rules.pop((plugin_id, rule_id), None) is None:
            return False
        self._sort_rules()
        return True

    def unregister_plugin_rules(self, plugin_id: str) -> int:
        keys = [key for key in self._rules if key[0] == plugin_id]
        for key in keys:
            del self._rules[key]
        if keys:
            self._sort_rules()
        return len(keys)

    def set_rule_enabled(self, rule_id: str, plugin_id: str, enabled: bool) -> bool:
        rule = self._rules.get((plugin_id, rule_id))
        if rule is None:
            return False
        rule.enabled = enabled
        return True

    def get_highlight(self, mod: Mod) -> HighlightResult | None:
        for rule in self._sorted_rules:
            if rule.enabled and matches_mod_condition(mod, rule.condition, rule.plugin_id, rule.rule_id):
                return HighlightResult(rule.background_color, rule.border_color, rule.rule_id, rule.plugin_id)
        return None

    def get_highlight_for_mod(self, mod: Mod) -> dict | None:
        result = self.get_highlight(mod)
        return asdict(result) if result is not None else None

    def _sort_rules(self) -> None:
        self._sorted_rules = tuple(sorted(self._rules.values(), key=lambda rule: rule.priority, reverse=True))
