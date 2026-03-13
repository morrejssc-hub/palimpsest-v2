"""GenesisHandler — first ever wakeup, no prior history."""
from __future__ import annotations
from typing import TYPE_CHECKING
from .base import Handler
from ..router import register

if TYPE_CHECKING:
    from ..events import EventStoreClient, Event


@register("genesis")
class GenesisHandler(Handler):
    """Handle the genesis event: no history, just the constitution."""

    def query_context(self, client: "EventStoreClient", trigger: "Event") -> list[dict]:
        return [{
            "role": "user",
            "content": (
                "This is the genesis event — the very first time this agent has been activated.\n"
                "There is no prior history. Read the constitution above, explore the workspace, "
                "and begin your first cycle of self-improvement."
            ),
        }]
