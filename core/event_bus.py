"""Dispatch game and mod changes in the order they were committed."""

import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any

logger = logging.getLogger(__name__)
PLUGIN_MOD_COMMAND = "plugin_mod_command"


class EventType(Enum):
    """事件类型枚举"""
    GAME_CHANGED = auto()
    MODS_CHANGED = auto()


@dataclass
class Event:
    """事件数据结构"""
    event_type: EventType
    data: dict[str, Any] = field(default_factory=dict)
    source: str | None = None


class EventBus:
    def __init__(self):
        self._listeners: dict[EventType, list[Callable[[Event], None]]] = {
            event_type: [] for event_type in EventType
        }
        self._pending_events: deque[Event] = deque()
        self._dispatching = False

    def subscribe(self, event_type: EventType, listener: Callable[[Event], None]):
        if listener not in self._listeners[event_type]:
            self._listeners[event_type].append(listener)

    def unsubscribe(self, event_type: EventType, listener: Callable[[Event], None]):
        if listener in self._listeners[event_type]:
            self._listeners[event_type].remove(listener)

    def emit(self, event: Event):
        self._pending_events.append(event)
        if self._dispatching:
            return
        self._dispatching = True
        try:
            # A callback can issue another Mod command during event delivery.
            while self._pending_events:
                self._dispatch(self._pending_events.popleft())
        finally:
            self._dispatching = False

    def _dispatch(self, event: Event):
        for listener in tuple(self._listeners[event.event_type]):
            try:
                listener(event)
            except (Exception, SystemExit):
                logger.exception("Listener failed for %s", event.event_type)

    def emit_game_changed(self, game_id: str, source: str | None = None):
        self.emit(Event(
            event_type=EventType.GAME_CHANGED,
            data={"game_id": game_id},
            source=source
        ))
