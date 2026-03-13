import logging
from dataclasses import dataclass
from typing import Dict, List, Optional
from collections import deque

from palimpsest_contracts.events import AGENT_INTERNAL_EVENTS
from palimpsest_contracts.models import Event

logger = logging.getLogger(__name__)


@dataclass
class RouteEntry:
    generation: int
    workspace_ref: str
    runtime_image: str


class Router:
    """Manages event routing and queueing for the single-Job guarantee."""

    def __init__(self):
        self._current_gen: int = 0
        self._routes: Dict[str, RouteEntry] = {}
        self._queue: deque[Event] = deque()
        self._active_job_generation: Optional[int] = None

    def update_subscriptions(
        self,
        generation: int,
        event_types: List[str],
        workspace_ref: str = "",
        runtime_image: str = "",
    ):
        """Update routing table for a generation.

        The route captures the generation plus the code anchor (`workspace_ref`) and,
        optionally, the runtime image that should execute it.
        """
        logger.info(
            f"Updating subscriptions for Gen {generation}: {event_types} "
            f"(workspace_ref={workspace_ref or '<default>'})"
        )
        self._current_gen = generation
        self._routes.clear()

        for etype in event_types:
            self._routes[etype] = RouteEntry(
                generation=generation,
                workspace_ref=workspace_ref,
                runtime_image=runtime_image,
            )

    def route(self, event: Event):
        """Process an incoming event. Enqueues if it matches subscriptions."""
        if event.source_id == "supervisor":
            return

        if event.type in AGENT_INTERNAL_EVENTS:
            return

        route_entry = self._routes.get(event.type) or self._routes.get("*")
        if route_entry:
            logger.info(f"Enqueuing event {event.id} ({event.type}) for Gen {route_entry.generation}")
            self._queue.append(event)

    def next_dispatch(self) -> Optional[tuple[Event, RouteEntry]]:
        """Get the next event to dispatch if no job is running for that generation."""
        if not self._queue:
            return None

        event = self._queue[0]
        route_entry = self._routes.get(event.type) or self._routes.get("*")

        if not route_entry:
            self._queue.popleft()
            return self.next_dispatch()

        if self._active_job_generation == route_entry.generation:
            return None

        self._queue.popleft()
        self._active_job_generation = route_entry.generation
        return event, route_entry

    def mark_job_running(self, generation: int):
        self._active_job_generation = generation

    def mark_job_done(self, generation: int):
        """Clear the active job lock."""
        if self._active_job_generation == generation:
            self._active_job_generation = None
