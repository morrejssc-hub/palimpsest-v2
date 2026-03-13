"""Lightweight EventStore HTTP client shared by Agent and Supervisor."""
from __future__ import annotations

from typing import Any, Optional

import httpx

from .models import Event, SourceRegistration, WebhookRegistration


class EventStoreError(Exception):
    pass


class EventStoreClient:
    def __init__(self, base_url: str, agent_id: str, session_id: Optional[str] = None):
        self.base_url = base_url.rstrip("/")
        self.agent_id = agent_id
        self.session_id = session_id
        self._client = httpx.Client(base_url=self.base_url, timeout=10.0)

    def close(self) -> None:
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def register_source(self, kind: str = "agent", metadata: dict[str, Any] | None = None) -> None:
        payload = SourceRegistration(id=self.agent_id, kind=kind, metadata=metadata or {})
        try:
            resp = self._client.post("/sources", json=payload.model_dump())
            if resp.status_code not in (201, 409):
                resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise EventStoreError(f"register_source failed: {exc}") from exc

    def append(self, type: str, data: dict[str, Any] | None = None) -> Event:
        payload: dict[str, Any] = {
            "source_id": self.agent_id,
            "type": type,
            "data": data or {},
        }
        if self.session_id:
            payload["session_id"] = self.session_id
        resp = self._client.post("/events", json=payload)
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise EventStoreError(f"append_event failed ({type}): {exc}") from exc
        return _parse_event(resp.json())

    def get_event(self, event_id: str) -> Event:
        resp = self._client.get(f"/events/{event_id}")
        if resp.status_code == 404:
            raise EventStoreError(f"Event {event_id} not found")
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise EventStoreError(f"get_event failed: {exc}") from exc
        return _parse_event(resp.json())

    def query(
        self,
        type: str | None = None,
        source: str | None = None,
        plan_id: str | None = None,
        task_id: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 50,
        order: str = "asc",
        cursor: str | None = None,
    ) -> list[Event]:
        events, _ = self.query_with_meta(
            type=type,
            source=source,
            plan_id=plan_id,
            task_id=task_id,
            since=since,
            until=until,
            limit=limit,
            order=order,
            cursor=cursor,
        )
        return events

    def query_with_meta(
        self,
        type: str | None = None,
        source: str | None = None,
        plan_id: str | None = None,
        task_id: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 50,
        order: str = "asc",
        cursor: str | None = None,
    ) -> tuple[list[Event], str | None]:
        params: dict[str, Any] = {"limit": limit, "order": order}
        if type:
            params["type"] = type
        if source:
            params["source"] = source
        if plan_id:
            params["plan_id"] = plan_id
        if task_id:
            params["task_id"] = task_id
        if since:
            params["since"] = since
        if until:
            params["until"] = until
        if cursor:
            params["cursor"] = cursor

        resp = self._client.get("/events", params=params)
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise EventStoreError(f"query_events failed: {exc}") from exc
        events = [_parse_event(item) for item in resp.json()]
        next_cursor = resp.headers.get("X-Next-Cursor")
        return events, next_cursor

    def get_stats(self) -> dict[str, Any]:
        resp = self._client.get("/events/stats")
        resp.raise_for_status()
        return resp.json()

    def register_webhook(self, url: str, event_types: list[str], secret: str | None = None) -> str:
        payload = WebhookRegistration(url=url, event_types=event_types, secret=secret)
        resp = self._client.post("/webhooks", json=payload.model_dump())
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise EventStoreError(f"register_webhook failed: {exc}") from exc
        return resp.json()["id"]

    def delete_webhook(self, webhook_id: str) -> None:
        resp = self._client.delete(f"/webhooks/{webhook_id}")
        if resp.status_code == 404:
            return
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise EventStoreError(f"delete_webhook failed: {exc}") from exc

    def list_webhooks(self) -> list[dict[str, Any]]:
        resp = self._client.get("/webhooks")
        resp.raise_for_status()
        return resp.json()


def _parse_event(raw: dict[str, Any]) -> Event:
    return Event(
        id=str(raw["id"]),
        source_id=raw["source_id"],
        type=raw["type"],
        ts=raw["ts"],
        data=raw.get("data", {}),
        session_id=raw.get("session_id"),
    )
