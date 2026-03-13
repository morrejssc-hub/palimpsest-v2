from unittest.mock import MagicMock
import pytest
from supervisor.poller import Poller
from palimpsest_contracts.client import EventStoreClient
from palimpsest_contracts.models import Event

@pytest.fixture
def mock_client():
    return MagicMock(spec=EventStoreClient)

def test_poller_fetches_events_and_updates_cursor(mock_client):
    poller = Poller(mock_client)
    
    # First poll
    mock_client.query_with_meta.return_value = (
        [
            Event("1", "src", "type1", "2024-01-01T00:00:00Z", {}),
            Event("2", "src", "type2", "2024-01-01T00:00:01Z", {}),
        ],
        None,
    )
    
    events = poller.poll()
    assert len(events) == 2
    assert events[1].id == "2"
    assert poller._last_seen_ts == "2024-01-01T00:00:01Z"
    assert poller._cursor == "2024-01-01T00:00:01Z|2"
    
    mock_client.query_with_meta.assert_called_with(since=None, order="asc", limit=100)
    
    # Second poll uses cursor mode
    mock_client.query_with_meta.return_value = (
        [
            Event("3", "src", "type3", "2024-01-01T00:00:02Z", {}),
        ],
        None,
    )
    events2 = poller.poll()
    assert len(events2) == 1
    assert poller._last_seen_ts == "2024-01-01T00:00:02Z"
    assert poller._cursor == "2024-01-01T00:00:02Z|3"
    
    mock_client.query_with_meta.assert_called_with(cursor="2024-01-01T00:00:01Z|2", order="asc", limit=100)

def test_poller_handles_client_errors_gracefully(mock_client):
    poller = Poller(mock_client)
    mock_client.query_with_meta.side_effect = Exception("network error")
    
    events = poller.poll()
    assert events == []
    assert poller._last_seen_ts is None
