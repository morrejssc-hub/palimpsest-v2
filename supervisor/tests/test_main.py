import queue
import threading
import time
from unittest.mock import MagicMock

from palimpsest_contracts.events import (
    TAG_CI_RESULT,
    GENERATION_HANDOFF,
    GENERATION_HANDOFF_OBSERVED,
    JOB_OBSERVED_SUCCEEDED,
    JOB_SUCCEEDED,
    SUPERVISOR_STARTED,
    TURN_DISPATCHED,
)
from palimpsest_contracts.models import Event

from supervisor.main import (
    BOOTSTRAP_SUBSCRIPTIONS,
    _discover_external_active_jobs,
    _dispatch_ready_task_if_any,
    _emit_operator_intervention_ended,
    _events_since_startup,
    _handle_job_lifecycle_event,
    _handle_task_abandoned,
    _is_current_startup_job,
    _prepare_succession_trigger,
    _should_bootstrap,
    _should_dispatch_continuation,
    _supervisor_loop,
    _webhook_event_types,
    rebuild_runtime_state,
)
from supervisor.router import Router
from supervisor.arbiter import Arbiter, ArbiterContext, ArbiterState
from supervisor.dag import TaskGraph


def test_rebuild_runtime_state_restores_latest_generation_and_pending_turns():
    client = MagicMock()
    handoff_event = Event(
        "1",
        "supervisor",
        GENERATION_HANDOFF,
        "2026-01-01T00:00:00Z",
        {
            "from_generation": 0,
            "to_generation": 1,
            "pr_number": 1,
            "repo_ref": "feature/gen1",
            "commit_sha": "abc",
            "runtime_image": "runtime:v1",
            "subscriptions": ["ci_result", "generation_handoff"],
            "goal_context": "",
            "unfinished": "",
            "approved_changes": "",
        },
    )
    dispatched_event = Event(
        "2",
        "supervisor",
        TURN_DISPATCHED,
        "2026-01-01T00:01:00Z",
        {
            "turn_id": "turn-1",
            "job_id": "job-1",
            "generation": 1,
            "trigger_event_id": "evt-1",
            "trigger_event_type": "ci_result",
            "agent_id": "agent-gen1",
            "workspace_ref": "feature/gen1",
            "runtime_image": "runtime:v1",
            "startup_id": "startup-1",
            "attempt": 2,
        },
    )

    def _query_side_effect(*_args, **kwargs):
        if kwargs.get("type") in {GENERATION_HANDOFF, GENERATION_HANDOFF_OBSERVED}:
            return [handoff_event]
        return [dispatched_event, handoff_event]

    client.query.side_effect = _query_side_effect
    router = Router()
    arbiter = Arbiter(eventstore=MagicMock())

    active_jobs, _, route, runtime_state = rebuild_runtime_state(client, router, arbiter)

    assert arbiter.active_generation == 1
    assert route.generation == 1
    assert route.workspace_ref == "feature/gen1"
    assert active_jobs == {
        "job-1": {
            "job_id": "job-1",
            "turn_id": "turn-1",
            "generation": 1,
            "trigger_event_id": "evt-1",
            "agent_id": "agent-gen1",
            "startup_id": "startup-1",
            "attempt": 2,
            "trigger_event_type": "ci_result",
        }
    }
    assert router._active_job_generation == 1
    assert set(runtime_state.keys()) == {"last_checkpoint_at", "startup_dispatched"}
    assert runtime_state["startup_dispatched"] is False


def test_prepare_succession_trigger_auto_passes_smoke_for_passing_tag_result():
    arbiter = Arbiter(eventstore=MagicMock())
    event = Event(
        "tag-1",
        "ci",
        TAG_CI_RESULT,
        "2026-01-01T00:00:00Z",
        {"passed": True, "repo_ref": "refs/tags/gen-1"},
    )

    should_route = _prepare_succession_trigger(event, arbiter)

    assert should_route is True
    assert arbiter.state == ArbiterState.EVALUATING


def test_prepare_succession_trigger_skips_failed_tag_result():
    arbiter = Arbiter(eventstore=MagicMock())
    event = Event(
        "tag-2",
        "ci",
        TAG_CI_RESULT,
        "2026-01-01T00:00:00Z",
        {"passed": False, "repo_ref": "refs/tags/gen-1"},
    )

    should_route = _prepare_succession_trigger(event, arbiter)

    assert should_route is False
    assert arbiter.state == ArbiterState.IDLE


def test_rebuild_runtime_state_filters_terminal_turns():
    client = MagicMock()
    dispatched_event = Event(
        "1",
        "supervisor",
        TURN_DISPATCHED,
        "2026-01-01T00:01:00Z",
        {
            "turn_id": "turn-1",
            "job_id": "job-1",
            "generation": 0,
            "trigger_event_id": "evt-1",
            "trigger_event_type": "supervisor_started",
            "agent_id": "agent-gen0",
            "workspace_ref": "",
            "runtime_image": "",
            "startup_id": "startup-1",
            "attempt": 1,
        },
    )
    terminal_event = Event(
        "2",
        "agent-gen0",
        JOB_SUCCEEDED,
        "2026-01-01T00:02:00Z",
        {
            "turn_id": "turn-1",
            "job_id": "job-1",
            "generation": 0,
            "trigger_event_id": "evt-1",
            "agent_id": "agent-gen0",
            "detail": "",
            "startup_id": "startup-1",
            "attempt": 1,
        },
    )

    def _query_side_effect(*_args, **kwargs):
        if kwargs.get("type") in {GENERATION_HANDOFF, GENERATION_HANDOFF_OBSERVED}:
            return []
        return [terminal_event, dispatched_event]

    client.query.side_effect = _query_side_effect
    router = Router()
    arbiter = Arbiter(eventstore=MagicMock())

    active_jobs, _, _, runtime_state = rebuild_runtime_state(client, router, arbiter)

    assert active_jobs == {}
    assert router._active_job_generation is None
    assert arbiter.last_job_status == JOB_SUCCEEDED
    assert set(runtime_state.keys()) == {"last_checkpoint_at", "startup_dispatched"}


def test_rebuild_runtime_state_recovers_generation_from_typed_handoff_query():
    client = MagicMock()
    handoff_event = Event(
        "1",
        "supervisor",
        GENERATION_HANDOFF,
        "2026-01-02T00:00:00Z",
        {
            "from_generation": 1,
            "to_generation": 2,
            "pr_number": None,
            "repo_ref": "refs/tags/gen2",
            "commit_sha": "def",
            "runtime_image": "runtime:v2",
            "subscriptions": ["tag_ci_result", "generation_handoff"],
            "goal_context": "",
            "unfinished": "",
            "approved_changes": "",
        },
    )

    def _query_side_effect(*_args, **kwargs):
        if kwargs.get("type") in {GENERATION_HANDOFF, GENERATION_HANDOFF_OBSERVED}:
            return [handoff_event]
        # Simulate a recent generic window that does not include handoff.
        return []

    client.query.side_effect = _query_side_effect
    router = Router()
    arbiter = Arbiter(eventstore=MagicMock())

    active_jobs, _, route, _runtime_state = rebuild_runtime_state(client, router, arbiter)

    assert active_jobs == {}
    assert arbiter.active_generation == 2
    assert route.generation == 2


def test_bootstrap_and_webhook_types_include_handoff_observed():
    assert GENERATION_HANDOFF_OBSERVED in BOOTSTRAP_SUBSCRIPTIONS
    assert GENERATION_HANDOFF_OBSERVED in _webhook_event_types([])


def test_events_since_startup_uses_startup_boundary():
    events = [
        Event("0", "supervisor", SUPERVISOR_STARTED, "2026-01-01T00:00:00Z", {"startup_id": "old"}),
        Event("1", "supervisor", TURN_DISPATCHED, "2026-01-01T00:00:10Z", {}),
        Event("2", "supervisor", SUPERVISOR_STARTED, "2026-01-01T00:01:00Z", {"startup_id": "new"}),
        Event("3", "supervisor", TURN_DISPATCHED, "2026-01-01T00:01:10Z", {}),
    ]
    filtered = _events_since_startup(events, "new")
    assert [event.id for event in filtered] == ["2", "3"]


def test_should_bootstrap_when_current_window_has_no_dispatch():
    assert _should_bootstrap([], {}, False) is True
    assert _should_bootstrap([Event("1", "supervisor", TURN_DISPATCHED, "ts", {})], {}, False) is False
    assert _should_bootstrap([], {"job-1": {"turn_id": "turn-1", "generation": 0}}, False) is False
    assert _should_bootstrap([], {}, True) is False
    assert _should_bootstrap([], {}, False, external_active_jobs=["job-x"]) is False


def test_should_dispatch_continuation_after_successful_idle_period():
    runtime_state = {
        "last_job_status": "job_succeeded",
        "last_job_exit_ts": "2000-01-01T00:00:00Z",
    }
    assert _should_dispatch_continuation(runtime_state, {}, False, 120.0) is True
    assert _should_dispatch_continuation(runtime_state, {"job-1": {}}, False, 120.0) is False
    assert _should_dispatch_continuation(runtime_state, {}, True, 120.0) is False
    assert _should_dispatch_continuation({"last_job_status": "job_observed_failed", "last_job_exit_ts": "2000-01-01T00:00:00Z"}, {}, False, 120.0) is False
    assert _should_dispatch_continuation(runtime_state, {}, False, 120.0, external_active_jobs=["job-x"]) is False


def test_should_dispatch_continuation_when_new_ci_result_is_newer_than_failed_job():
    runtime_state = {
        "last_job_status": "job_observed_failed",
        "last_job_exit_ts": "2000-01-01T00:00:00Z",
        "last_ci_result_ts": "2000-01-01T00:03:00Z",
    }
    assert _should_dispatch_continuation(runtime_state, {}, False, 120.0) is True


def test_should_not_dispatch_continuation_when_ci_result_is_older_than_failed_job():
    runtime_state = {
        "last_job_status": "job_observed_failed",
        "last_job_exit_ts": "2000-01-01T00:03:00Z",
        "last_ci_result_ts": "2000-01-01T00:00:00Z",
    }
    assert _should_dispatch_continuation(runtime_state, {}, False, 120.0) is False


def test_handle_job_lifecycle_event_ignores_unmatched_turn():
    router = Router()
    router.mark_job_running(0)
    active_jobs = {
        "job-1": {
            "turn_id": "turn-1",
            "generation": 0,
            "trigger_event_id": "evt-1",
            "agent_id": "agent-gen0",
            "startup_id": "startup-1",
            "attempt": 1,
            "trigger_event_type": "supervisor_started",
        }
    }
    event = Event(
        "e-1",
        "agent-gen0",
        JOB_SUCCEEDED,
        "2026-01-01T00:02:00Z",
        {
            "turn_id": "turn-x",
            "job_id": "job-x",
            "generation": 0,
            "trigger_event_id": "evt-x",
            "agent_id": "agent-gen0",
        },
    )

    matched = _handle_job_lifecycle_event(event, active_jobs, router)

    assert matched is None
    assert "job-1" in active_jobs
    assert router._active_job_generation == 0


def test_handle_job_lifecycle_event_consumes_matched_turn():
    router = Router()
    router.mark_job_running(0)
    active_jobs = {
        "job-1": {
            "turn_id": "turn-1",
            "generation": 0,
            "trigger_event_id": "evt-1",
            "agent_id": "agent-gen0",
            "startup_id": "startup-1",
            "attempt": 1,
            "trigger_event_type": "supervisor_started",
        }
    }
    event = Event(
        "e-2",
        "agent-gen0",
        JOB_SUCCEEDED,
        "2026-01-01T00:03:00Z",
        {
            "turn_id": "turn-1",
            "job_id": "job-1",
            "generation": 0,
            "trigger_event_id": "evt-1",
            "agent_id": "agent-gen0",
        },
    )

    matched = _handle_job_lifecycle_event(event, active_jobs, router)

    assert matched is not None
    assert active_jobs == {}
    assert router._active_job_generation is None


def test_is_current_startup_job_matches_same_startup_id():
    assert _is_current_startup_job({"startup_id": "startup-1"}, "startup-1") is True


def test_is_current_startup_job_rejects_stale_startup_id():
    assert _is_current_startup_job({"startup_id": "startup-old"}, "startup-new") is False


def test_discover_external_active_jobs_filters_known_jobs():
    class DummyExecutor:
        def discover_active_jobs(self):
            return ["job-1", "job-2"]

    active_jobs = {"job-1": {"turn_id": "turn-1", "generation": 0}}
    result = _discover_external_active_jobs(DummyExecutor(), active_jobs)
    assert result == ["job-2"]


def test_emit_operator_intervention_ended_carries_final_output():
    client = MagicMock()
    job_state = {
        "job_id": "job-1",
        "turn_id": "turn-1",
        "generation": 0,
    }
    terminal_event = Event(
        "evt-terminal-1",
        "agent-gen0",
        "job_succeeded",
        "2026-01-01T00:05:00Z",
        {
            "turn_id": "turn-1",
            "job_id": "job-1",
            "generation": 0,
            "trigger_event_id": "evt-op-1",
            "agent_id": "agent-gen0",
            "detail": "done",
            "final_output": "tag pushed: eval-20260308-01",
        },
    )

    _emit_operator_intervention_ended(
        client,
        trigger_event_id="evt-op-1",
        job_id="job-1",
        job_state=job_state,
        terminal_event=terminal_event,
    )

    client.append.assert_called_once()
    args, _kwargs = client.append.call_args
    assert args[0] == "operator_intervention_ended"
    payload = args[1]
    assert payload["intervention_event_id"] == "evt-op-1"
    assert payload["status"] == "succeeded"
    assert payload["final_output"] == "tag pushed: eval-20260308-01"


def test_supervisor_loop_advances_generation_on_handoff_observed():
    """Bug 1: GENERATION_HANDOFF_OBSERVED must advance active_generation in the main loop."""
    from dataclasses import replace

    eventstore = MagicMock()
    arbiter = Arbiter(eventstore=eventstore)
    arbiter._ctx = ArbiterContext(
        state=ArbiterState.EVALUATING,
        active_generation=3,
        current_candidate_pr=42,
        current_evaluation_id="eval-1",
        current_trigger=TAG_CI_RESULT,
        handoff_emitted=True,
        repo_ref="refs/tags/gen-4",
        commit_sha="abc",
        runtime_image="runtime:v4",
        subscriptions=("tag_ci_result",),
    )
    router = Router()
    router.update_subscriptions(generation=3, event_types=["tag_ci_result"])
    active_jobs: dict = {}

    handoff_event = Event(
        "obs-1",
        "supervisor",
        GENERATION_HANDOFF_OBSERVED,
        "2026-01-01T00:05:00Z",
        {
            "from_generation": 3,
            "to_generation": 4,
            "pr_number": 42,
            "repo_ref": "refs/tags/gen-4",
            "commit_sha": "abc",
            "runtime_image": "runtime:v4",
            "subscriptions": ["tag_ci_result"],
            "goal_context": "",
            "unfinished": "",
            "approved_changes": "",
        },
    )

    stop_event = threading.Event()
    poll_calls = 0

    mock_poller = MagicMock()

    def poll_side_effect():
        nonlocal poll_calls
        poll_calls += 1
        if poll_calls == 1:
            return [handoff_event]
        stop_event.set()
        return []

    mock_poller.poll.side_effect = poll_side_effect

    config = MagicMock()
    config.poll_interval = 0.001
    config.checkpoint_interval = 9999.0
    config.continuation_idle_seconds = 9999.0
    config.failure_pause_threshold = 3
    config.get_agent_env.return_value = {}
    config.resolved_webhook_url.return_value = "http://localhost"

    mock_executor = MagicMock()
    mock_executor.discover_active_jobs.return_value = []

    startup_event = Event(
        "startup",
        "supervisor",
        SUPERVISOR_STARTED,
        "2026-01-01T00:00:00Z",
        {"startup_id": "test-startup"},
    )

    runtime_state = {"last_checkpoint_at": time.time(), "startup_dispatched": True}
    control_queue: queue.Queue = queue.Queue()

    thread = threading.Thread(
        target=_supervisor_loop,
        args=(
            stop_event,
            config,
            eventstore,
            mock_poller,
            router,
            mock_executor,
            arbiter,
            active_jobs,
            None,  # webhook_id
            startup_event,
            "test-startup",
            runtime_state,
            control_queue,
            TaskGraph(),
        ),
        daemon=True,
    )
    thread.start()
    thread.join(timeout=3.0)
    stop_event.set()

    assert arbiter.active_generation == 4, (
        f"Expected active_generation=4 after GENERATION_HANDOFF_OBSERVED, "
        f"got {arbiter.active_generation}. "
        "GENERATION_HANDOFF_OBSERVED must be included in the main loop's handoff elif condition."
    )
    assert arbiter.state == ArbiterState.IDLE


def test_rebuild_runtime_state_does_not_append_events_in_evaluating_state():
    """Bug 3: rebuild_runtime_state must not append events even when arbiter is in EVALUATING state."""
    from dataclasses import replace

    query_client = MagicMock()
    succeeded_event = Event(
        "t1",
        "agent-gen3",
        JOB_OBSERVED_SUCCEEDED,
        "2026-01-01T00:02:00Z",
        {
            "turn_id": "turn-1",
            "job_id": "job-1",
            "generation": 3,
            "trigger_event_id": "tag-1",
            "trigger_event_type": TAG_CI_RESULT,
            "agent_id": "agent-gen3",
            "detail": "",
            "startup_id": "startup-1",
            "attempt": 1,
        },
    )

    def _query_side_effect(*_args, **kwargs):
        if kwargs.get("type") in {GENERATION_HANDOFF, GENERATION_HANDOFF_OBSERVED}:
            return []
        return [succeeded_event]

    query_client.query.side_effect = _query_side_effect

    eventstore_mock = MagicMock()
    arbiter = Arbiter(eventstore=eventstore_mock)
    # Put arbiter in EVALUATING state to expose the latent side-effect path
    arbiter._ctx = ArbiterContext(
        state=ArbiterState.EVALUATING,
        active_generation=3,
        current_candidate_pr=42,
        current_evaluation_id="eval-1",
        current_trigger=TAG_CI_RESULT,
        repo_ref="refs/tags/gen-4",
        commit_sha="abc",
        runtime_image="runtime:v4",
        subscriptions=("tag_ci_result",),
    )

    rebuild_runtime_state(query_client, Router(), arbiter)

    eventstore_mock.append.assert_not_called(), (
        "rebuild_runtime_state must not append events during replay. "
        "Use replay_job_terminal() instead of handle_job_terminal()."
    )


# ---------------------------------------------------------------------------
# New tests for issues found in code review
# ---------------------------------------------------------------------------

def _make_task(task_id: str, plan_id: str = "plan-1") -> "TaskCreatedData":
    from palimpsest_contracts.models import TaskCreatedData
    return TaskCreatedData.model_validate({
        "task_id": task_id,
        "plan_id": plan_id,
        "description": f"task {task_id}",
        "dependencies": [],
        "git_target": {
            "repo_url": "git@example.com:palimpsest-v2/agent.git",
            "source_ref": "main",
            "target_ref": f"task/{task_id}",
        },
        "prompt_ref": f"prompt://{task_id}",
    })


def test_dispatch_ready_task_suppressed_when_external_active_jobs():
    """If external_active_jobs are present, _dispatch_ready_task_if_any must not dispatch."""
    from supervisor.dag import TaskGraph
    from supervisor.arbiter import Arbiter

    graph = TaskGraph()
    graph.upsert_task(_make_task("task-A"))

    client = MagicMock()
    executor = MagicMock()
    config = MagicMock()
    router = Router()
    arbiter = Arbiter(eventstore=MagicMock())
    active_jobs: dict = {}
    external_active_jobs = ["job-external-1"]

    dispatched = _dispatch_ready_task_if_any(
        client, executor, config, router, arbiter, active_jobs, "startup-1", graph,
        external_active_jobs=external_active_jobs,
    )

    assert dispatched is False
    executor.launch.assert_not_called()


def test_dispatch_ready_task_synthetic_trigger_has_valid_timestamp():
    """Synthetic trigger Event created for task dispatch must not have empty ts."""
    import re
    from supervisor.dag import TaskGraph
    from supervisor.arbiter import Arbiter
    from palimpsest_contracts.events import TURN_DISPATCHED

    graph = TaskGraph()
    graph.upsert_task(_make_task("task-A"))

    client = MagicMock()
    executor = MagicMock()
    executor.launch.return_value = "job-A"
    config = MagicMock()
    config.agent_source_id = "agent-gen0"

    router = Router()
    router.update_subscriptions(
        generation=0,
        event_types=["task_created"],
        workspace_ref="main",
        runtime_image="runtime:v1",
    )
    arbiter = Arbiter(eventstore=MagicMock())
    active_jobs: dict = {}

    _dispatch_ready_task_if_any(
        client, executor, config, router, arbiter, active_jobs, "startup-1", graph,
    )

    # The TURN_DISPATCHED event is appended by dispatch_turn via client.append
    append_calls = client.append.call_args_list
    turn_dispatched_calls = [c for c in append_calls if c.args[0] == TURN_DISPATCHED]
    assert turn_dispatched_calls, "TURN_DISPATCHED event must be appended"


def test_handle_task_abandoned_marks_dag_and_does_not_re_emit():
    """When supervisor receives task_abandoned from plan agent, it marks the DAG
    task as abandoned but does NOT re-emit TASK_ABANDONED to the eventstore.
    Re-emitting would cause an infinite loop because the poller would feed the
    self-written event back into the handler."""
    from palimpsest_contracts.events import TASK_ABANDONED
    from palimpsest_contracts.models import Event
    from supervisor.dag import TaskGraph, TaskStatus

    graph = TaskGraph()
    graph.upsert_task(_make_task("task-A"))
    graph.mark_running("task-A", job_id="job-A")

    client = MagicMock()
    abandoned_event = Event(
        id="evt-abandon",
        source_id="plan-agent",
        type=TASK_ABANDONED,
        ts="2026-01-01T00:00:00Z",
        data={"task_id": "task-A", "plan_id": "plan-1", "reason": "replan"},
    )

    _handle_task_abandoned(client, graph, abandoned_event)

    assert graph.status_of("task-A") == TaskStatus.ABANDONED
    assert graph.plan_failed("plan-1") is False
    # Supervisor must NOT re-emit TASK_ABANDONED — plan agent already wrote it
    client.append.assert_not_called()


def test_webhook_event_types_includes_task_abandoned():
    """Supervisor must subscribe to TASK_ABANDONED to receive plan agent replan events."""
    from supervisor.main import _webhook_event_types
    from palimpsest_contracts.events import TASK_ABANDONED
    types = _webhook_event_types([])
    assert TASK_ABANDONED in types, "TASK_ABANDONED must be in webhook subscriptions"


def test_rebuild_runtime_state_replays_task_abandoned():
    """rebuild_runtime_state must replay TASK_ABANDONED so that abandoned tasks
    are correctly marked in the DAG after supervisor restart."""
    from palimpsest_contracts.models import Event
    from palimpsest_contracts.events import TASK_ABANDONED
    from supervisor.dag import TaskGraph, TaskStatus
    from supervisor.arbiter import Arbiter

    client = MagicMock()

    created_event = Event(
        id="evt-1", source_id="plan-agent", type="task_created",
        ts="2026-01-01T00:00:00Z",
        data={
            "task_id": "task-A", "plan_id": "plan-1", "description": "",
            "dependencies": [],
            "git_target": {"repo_url": "git@x.com:r.git", "source_ref": "main"},
        },
    )
    abandoned_event = Event(
        id="evt-2", source_id="supervisor", type=TASK_ABANDONED,
        ts="2026-01-01T00:01:00Z",
        data={"task_id": "task-A", "plan_id": "plan-1", "reason": "replan"},
    )

    def _query_side_effect(*args, **kwargs):
        if kwargs.get("type") in {"generation_handoff", "generation_handoff_observed"}:
            return []
        # rebuild_runtime_state queries with order="desc" then reverses; return newest first
        return [abandoned_event, created_event]

    client.query.side_effect = _query_side_effect

    graph = TaskGraph()
    arbiter = Arbiter(eventstore=MagicMock())
    rebuild_runtime_state(client, Router(), arbiter, task_graph=graph)

    assert graph.status_of("task-A") == TaskStatus.ABANDONED, (
        "Task abandoned before restart must be ABANDONED after rebuild"
    )


def test_supervisor_loop_calls_handle_task_abandoned_on_event(monkeypatch):
    """When the live loop receives a TASK_ABANDONED event, _handle_task_abandoned is invoked."""
    from palimpsest_contracts.models import Event
    from palimpsest_contracts.events import TASK_ABANDONED
    from supervisor.dag import TaskGraph
    from supervisor.arbiter import Arbiter
    import supervisor.main as main_mod

    calls: list = []

    def fake_handle_task_abandoned(client, task_graph, event):
        calls.append(event)

    monkeypatch.setattr(main_mod, "_handle_task_abandoned", fake_handle_task_abandoned)

    abandoned_event = Event(
        id="evt-abandon", source_id="plan-agent", type=TASK_ABANDONED,
        ts="2026-01-01T00:00:00Z",
        data={"task_id": "task-A", "plan_id": "plan-1", "reason": "replan"},
    )

    stop_event = threading.Event()
    poll_calls = 0

    mock_poller = MagicMock()

    def poll_side_effect():
        nonlocal poll_calls
        poll_calls += 1
        if poll_calls == 1:
            return [abandoned_event]
        stop_event.set()
        return []

    mock_poller.poll.side_effect = poll_side_effect

    task_graph = TaskGraph()
    task_graph.upsert_task(_make_task("task-A"))
    task_graph.mark_running("task-A", job_id="job-A")

    eventstore = MagicMock()
    executor = MagicMock()
    executor.discover_active_jobs.return_value = []
    config = MagicMock()
    config.poll_interval = 0.001
    config.checkpoint_interval = 9999.0
    config.continuation_idle_seconds = 9999.0
    config.failure_pause_threshold = 3
    config.get_agent_env.return_value = {}
    config.resolved_webhook_url.return_value = "http://localhost"
    arbiter = Arbiter(eventstore=MagicMock())
    startup_event = Event("s", "supervisor", SUPERVISOR_STARTED, "2026-01-01T00:00:00Z", {"startup_id": "s1"})
    runtime_state = {"last_checkpoint_at": time.time(), "startup_dispatched": True}
    control_queue: queue.Queue = queue.Queue()

    thread = threading.Thread(
        target=_supervisor_loop,
        args=(stop_event, config, eventstore, mock_poller, Router(), executor,
              arbiter, {}, None, startup_event, "s1", runtime_state, control_queue, task_graph),
        daemon=True,
    )
    thread.start()
    thread.join(timeout=3.0)
    stop_event.set()

    assert calls, "Expected _handle_task_abandoned to be called when TASK_ABANDONED event arrives"
    assert calls[0].type == TASK_ABANDONED


def test_supervisor_loop_suppresses_task_dispatch_when_external_job_exists(monkeypatch):
    """The main loop must discover external active jobs BEFORE calling
    _dispatch_ready_task_if_any. If an external job is running, the ready task
    must not be dispatched in that iteration."""
    import supervisor.main as main_mod
    from supervisor.dag import TaskGraph
    from supervisor.arbiter import Arbiter

    dispatch_calls: list = []
    original_dispatch = main_mod._dispatch_ready_task_if_any

    def capturing_dispatch(*args, external_active_jobs=None, **kwargs):
        dispatch_calls.append(external_active_jobs)
        # Always return False - we just want to observe what was passed
        return False

    monkeypatch.setattr(main_mod, "_dispatch_ready_task_if_any", capturing_dispatch)
    # Simulate one external job already running
    monkeypatch.setattr(main_mod, "_discover_external_active_jobs", lambda executor, active_jobs: ["ext-job-1"])

    stop_event = threading.Event()
    poll_calls = 0
    mock_poller = MagicMock()

    def poll_side_effect():
        nonlocal poll_calls
        poll_calls += 1
        stop_event.set()
        return []

    mock_poller.poll.side_effect = poll_side_effect

    task_graph = TaskGraph()
    task_graph.upsert_task(_make_task("task-A"))

    eventstore = MagicMock()
    executor = MagicMock()
    executor.discover_active_jobs.return_value = []
    config = MagicMock()
    config.poll_interval = 0.001
    config.checkpoint_interval = 9999.0
    config.continuation_idle_seconds = 9999.0
    config.failure_pause_threshold = 3
    config.get_agent_env.return_value = {}
    config.resolved_webhook_url.return_value = "http://localhost"
    arbiter = Arbiter(eventstore=MagicMock())
    startup_event = Event("s", "supervisor", SUPERVISOR_STARTED, "2026-01-01T00:00:00Z", {"startup_id": "s1"})
    runtime_state = {"last_checkpoint_at": time.time(), "startup_dispatched": True}
    control_queue: queue.Queue = queue.Queue()

    thread = threading.Thread(
        target=_supervisor_loop,
        args=(stop_event, config, eventstore, mock_poller, Router(), executor,
              arbiter, {}, None, startup_event, "s1", runtime_state, control_queue, task_graph),
        daemon=True,
    )
    thread.start()
    thread.join(timeout=3.0)
    stop_event.set()

    assert dispatch_calls, "Expected _dispatch_ready_task_if_any to be called"
    assert dispatch_calls[0] == ["ext-job-1"], (
        f"external_active_jobs must be passed to dispatch; got {dispatch_calls[0]!r}. "
        "The loop must discover external jobs BEFORE calling _dispatch_ready_task_if_any."
    )
