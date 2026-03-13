from palimpsest_contracts.models import EventCreate, EventResponse, SourceCreate, WebhookCreate, WebhookResponse

from .app import app
from .database import get_session, init_db
from .models import Base, EventRecord, LLMResponseRecord, SourceRecord, WebhookRecord
from .store import append_event, create_webhook, delete_webhook, get_event_by_id, get_source, get_stats, get_webhook, list_sources, list_webhooks, query_events, register_source

Event = EventResponse
Webhook = WebhookResponse

__all__ = [
    "app",
    "Base",
    "SourceRecord", "EventRecord", "LLMResponseRecord", "WebhookRecord",
    "SourceCreate", "EventCreate", "Event", "WebhookCreate", "Webhook",
    "append_event", "register_source", "list_sources", "get_source", "query_events", "get_stats",
    "get_event_by_id",
    "create_webhook", "list_webhooks", "get_webhook", "delete_webhook",
    "init_db", "get_session",
]
