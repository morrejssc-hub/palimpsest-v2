import logging
from typing import List

from palimpsest_contracts.client import EventStoreClient
from palimpsest_contracts.models import Event

logger = logging.getLogger(__name__)

class Poller:
    """Fallback poller to catch events if webhooks fail."""
    
    def __init__(self, client: EventStoreClient):
        self.client = client
        self._last_seen_ts: str | None = None
        self._cursor: str | None = None

    def poll(self, limit: int = 100) -> List[Event]:
        """Fetch new events since the last seen timestamp."""
        try:
            if self._cursor:
                events, next_cursor = self.client.query_with_meta(
                    cursor=self._cursor,
                    order="asc",
                    limit=limit,
                )
            else:
                events, next_cursor = self.client.query_with_meta(
                    since=self._last_seen_ts,
                    order="asc",
                    limit=limit,
                )
        except Exception as e:
            logger.error(f"Poll failed: {e}")
            return []

        if events:
            # EventStore timestamps are ISO format strings from the TS column
            self._last_seen_ts = events[-1].ts
            # Prefer server cursor when present; otherwise synthesize from last event.
            self._cursor = next_cursor or f"{events[-1].ts}|{events[-1].id}"
            
        return events
