"""DefaultHandler — fallback for unknown event types. Queries recent events."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

from .base import Handler
from .rendering import inline_text
from ..router import register

if TYPE_CHECKING:
    from ..events import EventStoreClient, Event


@register("*")
class DefaultHandler(Handler):
    """Fallback handler: provides the most recent N events as context."""

    LIMIT = 50

    def query_context(self, client: "EventStoreClient", trigger: "Event") -> list[dict]:
        events = client.query(limit=self.LIMIT, order="asc")
        timeline = _format_timeline(events, trigger)
        return [{"role": "user", "content": timeline}]


def _json_default(value: object) -> str:
    """Best-effort JSON serializer fallback for prompt rendering."""
    try:
        return repr(value)
    except Exception as exc:  # defensive: hostile/custom __repr__
        try:
            exc_text = str(exc)
        except Exception:
            exc_text = type(exc).__name__
        return f"<{type(value).__name__} repr-error: {exc_text}>"


def _json_dumps_safe(value: object, *, indent: int | None = None) -> str:
    return json.dumps(value, ensure_ascii=False, indent=indent, default=_json_default)


def _timestamp_text(value: object) -> str:
    """Render event timestamp text defensively for timeline display."""
    try:
        text = str(value)
    except Exception as exc:  # defensive: hostile/custom __str__
        try:
            exc_text = str(exc)
        except Exception:
            exc_text = type(exc).__name__
        return f"<{type(value).__name__} str-error: {exc_text}>"

    if "T" in text:
        return text.split("T", 1)[1][:8]
    return text


def _format_timeline(events, trigger) -> str:
    lines = [f"## Event Timeline (last {len(events)} events)\n"]
    for e in events:
        ts = _timestamp_text(e.ts)
        event_type = inline_text(e.type)
        data_preview = _json_dumps_safe(e.data)[:120] if e.data is not None else ""
        lines.append(f"[{ts}] {event_type} {data_preview}")

    trigger_type = inline_text(trigger.type)
    trigger_id = inline_text(trigger.id)
    lines.append(f"\n## Trigger Event\n\ntype: `{trigger_type}`\nid: `{trigger_id}`")
    if trigger.data is not None:
        lines.append(f"data:\n```json\n{_json_dumps_safe(trigger.data, indent=2)}\n```")

    return "\n".join(lines)
