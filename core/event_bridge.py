"""Translate host events into the plugin SDK's public events."""

from yh_mods_manager_sdk import PluginEventType, get_event_bus as get_plugin_event_bus

from .event_bus import Event, EventBus, EventType


def connect_plugin_events(event_bus: EventBus) -> None:
    event_bus.subscribe(EventType.MODS_CHANGED, _forward_mods_changed)
    event_bus.subscribe(EventType.GAME_CHANGED, _forward_game_changed)


def _forward_mods_changed(event: Event) -> None:
    publish = get_plugin_event_bus().publish
    change = event.data["change"]
    for mod_id in change.enabled:
        publish(PluginEventType.MOD_ENABLED, {"mod_id": mod_id})
    for mod_id in change.disabled:
        publish(PluginEventType.MOD_DISABLED, {"mod_id": mod_id})

    ids = list(dict.fromkeys((*change.enabled, *change.disabled, *change.added, *change.removed)))

    def payload():
        return {
            "revision": change.revision,
            "mod_id": ids[0] if len(ids) == 1 else "",
            "mod_ids": ids.copy(),
            "enabled_order": list(change.enabled_order),
            "disabled_order": list(change.disabled_order),
        }

    if ids or change.catalog_refreshed:
        publish(PluginEventType.MOD_LIST_CHANGED, payload())
    if change.order_changed:
        publish(PluginEventType.MOD_ORDER_CHANGED, payload())


def _forward_game_changed(event: Event) -> None:
    game_id = event.data.get("game_id", "")
    get_plugin_event_bus().publish(PluginEventType.GAME_CHANGED, {"game_id": game_id})
