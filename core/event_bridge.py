"""
事件总线桥接模块
将主程序内部事件总线(core.event_bus)的事件转发到SDK的插件事件总线(PluginEventBus)
确保插件能感知主程序状态变化，SDK接口不变
"""

import logging

from .event_bus import EventType, Event, get_event_bus

logger = logging.getLogger(__name__)

_bridge_initialized = False


def init_event_bridge():
    """初始化事件桥接，将core.event_bus的事件转发到PluginEventBus"""
    global _bridge_initialized
    if _bridge_initialized:
        return
    _bridge_initialized = True

    from plugin_system.plugin_events import get_event_bus as get_plugin_event_bus
    from yh_mods_manager_sdk import PluginEventType

    core_bus = get_event_bus()
    plugin_bus = get_plugin_event_bus()

    def _on_core_event(event: Event):
        """将core事件映射并转发到PluginEventBus"""
        mapping = {
            EventType.MOD_STATE_CHANGED: _forward_mod_state_changed,
            EventType.GAME_CHANGED: _forward_game_changed,
            EventType.MOD_DELETED: _forward_mod_list_changed,
            EventType.MOD_ADDED: _forward_mod_list_changed,
            EventType.MOD_LOCAL_UPDATED: _forward_mod_list_changed,
            EventType.MOD_METADATA_CHANGED: _forward_mod_metadata_changed,
        }

        forwarder = mapping.get(event.event_type)
        if forwarder:
            try:
                forwarder(plugin_bus, PluginEventType, event)
            except Exception as e:
                logger.error(f"Event bridge error for {event.event_type}: {e}")

    core_bus.subscribe_to_all(_on_core_event)


def _forward_mod_state_changed(plugin_bus, PluginEventType, event: Event):
    """转发Mod状态变更事件"""
    is_enabled = event.data.get("is_enabled", False)
    mod_id = event.data.get("mod_id", "")

    if is_enabled:
        plugin_bus.publish(PluginEventType.MOD_ENABLED, {"mod_id": mod_id})
    else:
        plugin_bus.publish(PluginEventType.MOD_DISABLED, {"mod_id": mod_id})

    plugin_bus.publish(PluginEventType.MOD_LIST_CHANGED, {"mod_id": mod_id})
    plugin_bus.publish(PluginEventType.MOD_ORDER_CHANGED, {"mod_id": mod_id})


def _forward_game_changed(plugin_bus, PluginEventType, event: Event):
    """转发游戏切换事件"""
    game_id = event.data.get("game_id", "")
    plugin_bus.publish(PluginEventType.GAME_CHANGED, {"game_id": game_id})


def _forward_mod_list_changed(plugin_bus, PluginEventType, event: Event):
    """转发Mod列表变更事件"""
    mod_id = event.data.get("mod_id", "")
    plugin_bus.publish(PluginEventType.MOD_LIST_CHANGED, {"mod_id": mod_id})


def _forward_mod_metadata_changed(plugin_bus, PluginEventType, event: Event):
    """转发Mod元数据变更事件"""
    mod_id = event.data.get("mod_id", "")
    plugin_bus.publish(PluginEventType.CONFIG_CHANGED, {"mod_id": mod_id, "config_type": "mod_metadata"})
