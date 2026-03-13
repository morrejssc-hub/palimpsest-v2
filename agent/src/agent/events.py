"""Backward-compat shim: re-exports from palimpsest_contracts.

This preserves import compatibility for internal agent modules that do:
    from .events import EventStoreClient, EventStoreError, Event
"""
from palimpsest_contracts.client import EventStoreClient, EventStoreError  # noqa: F401
from palimpsest_contracts.models import Event  # noqa: F401

__all__ = ["EventStoreClient", "EventStoreError", "Event"]
