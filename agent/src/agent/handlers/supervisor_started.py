"""Continuation handler for supervisor startup wakeups."""
from __future__ import annotations

from collections.abc import Mapping

from ..router import register
from .default import DefaultHandler
from .rendering import inline_text as _inline


@register("supervisor_started")
class SupervisorStartedHandler(DefaultHandler):
    """Guide startup-triggered turns toward inherited continuity work."""

    def query_context(self, client, trigger):
        base_messages = super().query_context(client, trigger)
        timeline_message = base_messages[0]["content"] if base_messages else ""

        raw_data = trigger.data
        data = raw_data if isinstance(raw_data, Mapping) else {}

        startup_id = data.get("startup_id")
        startup_text = _inline(startup_id) if startup_id is not None else ""

        status_lines = []
        if isinstance(raw_data, Mapping):
            if "startup_id" in data:
                if startup_id is None:
                    status_lines.append("- startup_id: `(null)`")
                elif startup_text:
                    status_lines.append(f"- startup_id: `{startup_text}`")
                else:
                    status_lines.append("- startup_id: `(empty)`")
            else:
                status_lines.append("- startup_id: `(missing)`")
        elif raw_data is None:
            status_lines.append("- startup_data: `(null)`")
        else:
            status_lines.append(f"- startup_data_type: `{_inline(type(raw_data).__name__)}`")
            raw_preview = _inline(raw_data)
            if raw_preview:
                status_lines.append(f"- startup_data: `{raw_preview}`")
            else:
                status_lines.append("- startup_data: `(empty)`")

        status_block = "\n".join(status_lines)
        if status_block:
            status_block = f"\n\n### Startup Status\n{status_block}"

        intro = (
            "## Supervisor Startup Wakeup\n\n"
            "You were triggered by `supervisor_started`, which usually means the control loop restarted and "
            "the system needs continuity from inherited workspace state. "
            "Inspect current repo state first, then make one small, verifiable improvement that leaves clean "
            "handoff context for the next run."
            f"{status_block}"
        )

        return [{"role": "user", "content": intro + "\n\n" + timeline_message}]
