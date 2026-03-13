"""Event router — maps trigger event types to handler classes."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .handlers.base import Handler
    from .events import Event

# Registry: event_type → Handler class
_REGISTRY: dict[str, type] = {}


def register(event_type: str):
    """Decorator: register a Handler class for a given event type."""
    if not isinstance(event_type, str):
        raise TypeError("event_type must be a string")

    normalized_event_type = event_type.strip()
    if not normalized_event_type:
        raise ValueError("event_type must not be blank")

    def decorator(cls):
        _REGISTRY[normalized_event_type] = cls
        return cls

    return decorator


def resolve(trigger: "Event") -> "Handler":
    """Return the handler instance for the trigger event type."""
    # Import here to avoid circular imports at module load
    from .handlers.default import DefaultHandler

    event_type = getattr(trigger, "type", None)
    if isinstance(event_type, str):
        event_type = event_type.strip()

    handler_cls = _REGISTRY.get(event_type)
    if handler_cls is None:
        handler_cls = _REGISTRY.get("*", DefaultHandler)
    return handler_cls()


def registered_types() -> list[str]:
    """Return all registered event types in stable sorted order."""
    return sorted(_REGISTRY.keys())
