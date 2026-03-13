import pytest
from supervisor.router import Router, RouteEntry
from palimpsest_contracts.events import AGENT_INTERNAL_EVENTS
from palimpsest_contracts.models import Event

@pytest.fixture
def router():
    return Router()

def test_router_update_subscriptions(router):
    router.update_subscriptions(1, ["ci_result", "genesis"])
    assert router._current_gen == 1
    assert "ci_result" in router._routes
    assert router._routes["ci_result"].generation == 1
    assert router._routes["ci_result"].workspace_ref == ""

def test_router_enqueues_subscribed_events(router):
    router.update_subscriptions(1, ["ci_result"])
    
    evt = Event("1", "src", "ci_result", "ts", {})
    router.route(evt)
    
    assert len(router._queue) == 1
    assert router._queue[0].id == "1"

def test_router_ignores_unsubscribed_events(router):
    router.update_subscriptions(1, ["ci_result"])
    evt = Event("1", "src", "unknown_type", "ts", {})
    router.route(evt)
    assert len(router._queue) == 0

def test_router_ignores_self_events(router):
    router.update_subscriptions(1, ["genesis"])
    evt = Event("1", "supervisor", "genesis", "ts", {})
    router.route(evt)
    assert len(router._queue) == 0

def test_router_ignores_internal_events(router):
    # Even if they were somehow subscribed
    router.update_subscriptions(1, list(AGENT_INTERNAL_EVENTS))
    evt = Event("1", "src", list(AGENT_INTERNAL_EVENTS)[0], "ts", {})
    router.route(evt)
    assert len(router._queue) == 0

def test_router_dispatch_locking(router):
    router.update_subscriptions(1, ["ci_result"])

    e1 = Event("1", "src", "ci_result", "ts", {})
    e2 = Event("2", "src", "ci_result", "ts", {})

    router.route(e1)
    router.route(e2)

    disp1 = router.next_dispatch()
    assert disp1 is not None
    evt, route = disp1
    assert evt.id == "1"
    assert route.generation == 1

    assert router.next_dispatch() is None

    router.mark_job_done(1)

    disp2 = router.next_dispatch()
    assert disp2 is not None
    assert disp2[0].id == "2"


def test_router_uses_wildcard_subscription(router):
    router.update_subscriptions(2, ["*"])
    evt = Event("9", "src", "external_stimulus", "ts", {})
    router.route(evt)

    disp = router.next_dispatch()
    assert disp is not None
    queued_event, route = disp
    assert queued_event.id == "9"
    assert route.generation == 2
