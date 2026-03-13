from dataclasses import replace
from unittest.mock import MagicMock

import pytest
from palimpsest_contracts.events import (
    EVALUATION_END,
    EVALUATION_STARTED,
    GENERATION_EVALUATION,
    GENERATION_HANDOFF,
    GENERATION_HANDOFF_OBSERVED,
    GENERATION_REJECTED,
    TAG_CI_RESULT,
)
from palimpsest_contracts.models import CIResultData, GenerationEvaluationData, GenerationHandoffData
from supervisor.arbiter import (
    Arbiter,
    ArbiterContext,
    ArbiterState,
    SUCCESSION_PROTOCOL,
    reduce_auto_handoff,
    reduce_generation_evaluation,
    reduce_handoff_consumed,
    reduce_smoke_test_result,
    reduce_tag_ci_result,
)


@pytest.fixture
def idle_ctx() -> ArbiterContext:
    return ArbiterContext(state=ArbiterState.IDLE, active_generation=0)


def test_succession_protocol_declares_consumed_and_produced_events():
    assert SUCCESSION_PROTOCOL.consumed_events[TAG_CI_RESULT].from_state == ArbiterState.IDLE
    assert SUCCESSION_PROTOCOL.consumed_events[TAG_CI_RESULT].to_state == ArbiterState.SMOKE_TESTING
    assert SUCCESSION_PROTOCOL.consumed_events[GENERATION_EVALUATION].from_state == ArbiterState.EVALUATING
    assert SUCCESSION_PROTOCOL.consumed_events[GENERATION_HANDOFF].from_state == ArbiterState.EVALUATING
    assert SUCCESSION_PROTOCOL.consumed_events[GENERATION_HANDOFF_OBSERVED].from_state == ArbiterState.EVALUATING
    assert SUCCESSION_PROTOCOL.produced_events[(ArbiterState.IDLE, ArbiterState.SMOKE_TESTING)] == (
        EVALUATION_STARTED,
    )
    assert SUCCESSION_PROTOCOL.produced_events[(ArbiterState.SMOKE_TESTING, ArbiterState.IDLE)] == (
        GENERATION_REJECTED,
        EVALUATION_END,
    )


def test_reduce_tag_ci_result_starts_evaluation_turn(idle_ctx: ArbiterContext):
    payload = CIResultData(passed=True, pr_number=42, subscriptions=["genesis", "commit_ci_result"])

    decision = reduce_tag_ci_result(idle_ctx, payload)

    assert decision.next_state.state == ArbiterState.SMOKE_TESTING
    assert decision.next_state.current_candidate_pr == 42
    assert decision.next_state.current_candidate["subscriptions"] == ["genesis", "commit_ci_result"]
    assert decision.events[0][0] == EVALUATION_STARTED
    assert decision.events[0][1]["trigger"] == "tag_ci_result"
    assert decision.side_effects == ()


def test_reduce_tag_ci_result_ignores_failed_candidate(idle_ctx: ArbiterContext):
    decision = reduce_tag_ci_result(idle_ctx, CIResultData(passed=False, pr_number=42))

    assert decision.next_state == idle_ctx
    assert decision.events == ()
    assert decision.side_effects == ()


def test_reduce_smoke_test_failure_rejects_candidate():
    ctx = ArbiterContext(
        state=ArbiterState.SMOKE_TESTING,
        active_generation=0,
        current_candidate_pr=42,
        current_evaluation_id="eval-1",
        current_trigger="tag_ci_result",
        current_candidate={"repo_ref": "refs/tags/gen-1", "commit_sha": "abc"},
    )

    decision = reduce_smoke_test_result(ctx, passed=False, reason="smoke failed")

    assert decision.next_state.state == ArbiterState.IDLE
    assert [event_type for event_type, _payload in decision.events] == [
        GENERATION_REJECTED,
        EVALUATION_END,
    ]
    assert decision.events[0][1]["reason"] == "smoke failed"
    assert decision.events[1][1]["status"] == "rejected"


def test_reduce_generation_evaluation_approval_waits_for_handoff():
    ctx = ArbiterContext(
        state=ArbiterState.EVALUATING,
        active_generation=0,
        current_candidate_pr=42,
        current_evaluation_id="eval-1",
        current_trigger="tag_ci_result",
    )

    decision = reduce_generation_evaluation(ctx, GenerationEvaluationData(approved=True))

    assert decision.next_state == ctx
    assert decision.events == ()


def test_reduce_auto_handoff_emits_once():
    ctx = ArbiterContext(
        state=ArbiterState.EVALUATING,
        active_generation=3,
        current_candidate_pr=42,
        current_evaluation_id="eval-1",
        current_trigger="tag_ci_result",
        runtime_image="runtime:v3",
        subscriptions=("tag_ci_result",),
        current_candidate={"repo_ref": "refs/tags/gen-3", "commit_sha": "abc"},
    )

    decision = reduce_auto_handoff(ctx)

    assert decision.next_state.handoff_emitted is True
    assert decision.events == (
        (
            GENERATION_HANDOFF_OBSERVED,
            {
                "from_generation": 3,
                "to_generation": 4,
                "pr_number": 42,
                "repo_ref": "refs/tags/gen-3",
                "commit_sha": "abc",
                "runtime_image": "runtime:v3",
                "subscriptions": ["tag_ci_result"],
                "goal_context": "",
                "unfinished": "",
                "approved_changes": "",
            },
        ),
    )

    duplicate = reduce_auto_handoff(decision.next_state)
    assert duplicate.events == ()


def test_reduce_generation_handoff_advances_generation_and_emits_evaluation_end():
    ctx = ArbiterContext(
        state=ArbiterState.EVALUATING,
        active_generation=3,
        current_candidate_pr=42,
        current_evaluation_id="eval-1",
        current_trigger="tag_ci_result",
        repo_ref="refs/tags/gen-4",
        commit_sha="abc",
        paused=True,
        consecutive_failures=2,
        last_job_status="job_observed_failed",
        last_job_exit_ts="2026-01-01T00:00:00Z",
        last_ci_result_ts="2026-01-01T00:01:00Z",
    )

    decision = reduce_handoff_consumed(
        ctx,
        4,
        handoff=GenerationHandoffData(
            from_generation=3,
            to_generation=4,
            pr_number=42,
            repo_ref="refs/tags/gen-4",
            commit_sha="abc",
            runtime_image="runtime:v4",
            subscriptions=["tag_ci_result"],
            goal_context="",
            unfinished="",
            approved_changes="",
        ),
    )

    assert decision.next_state.state == ArbiterState.IDLE
    assert decision.next_state.active_generation == 4
    assert decision.next_state.paused is True
    assert decision.next_state.consecutive_failures == 2
    assert decision.events[-1][0] == EVALUATION_END
    assert decision.events[-1][1]["status"] == "completed"


def test_reduce_generation_handoff_allows_anomalous_payload_if_it_advances():
    ctx = ArbiterContext(
        state=ArbiterState.EVALUATING,
        active_generation=3,
        current_candidate_pr=42,
        current_evaluation_id="eval-1",
        current_trigger="tag_ci_result",
        repo_ref="refs/tags/gen-4",
        commit_sha="abc",
    )

    decision = reduce_handoff_consumed(
        ctx,
        5,
        handoff=GenerationHandoffData(
            from_generation=1,
            to_generation=5,
            pr_number=99,
            repo_ref="refs/tags/gen-5",
            commit_sha="def",
            runtime_image="runtime:v5",
            subscriptions=["tag_ci_result"],
            goal_context="",
            unfinished="",
            approved_changes="",
        ),
    )

    assert decision.next_state.state == ArbiterState.IDLE
    assert decision.next_state.active_generation == 5
    assert decision.events[-1][0] == EVALUATION_END
    assert decision.events[-1][1]["generation"] == 5


def test_reduce_handoff_consumed_ignores_non_advancing_generation():
    ctx = ArbiterContext(
        state=ArbiterState.EVALUATING,
        active_generation=3,
        current_evaluation_id="eval-1",
        current_trigger="tag_ci_result",
    )

    decision = reduce_handoff_consumed(ctx, 3)

    assert decision.next_state == ctx
    assert decision.events == ()


def test_reduce_job_terminal_success_resets_failures_and_tracks_last_terminal():
    eventstore = MagicMock()
    arbiter = Arbiter(eventstore)
    arbiter.state = ArbiterState.EVALUATING
    arbiter.active_generation = 3
    arbiter.consecutive_failures = 2

    arbiter.handle_job_terminal(
        event_type="job_observed_succeeded",
        event_ts="2026-01-01T00:02:00Z",
        trigger_event_type=TAG_CI_RESULT,
    )

    assert arbiter.last_job_status == "job_observed_succeeded"
    assert arbiter.last_job_exit_ts == "2026-01-01T00:02:00Z"
    assert arbiter.consecutive_failures == 0


def test_reduce_job_terminal_failure_increments_failures():
    eventstore = MagicMock()
    arbiter = Arbiter(eventstore)

    arbiter.handle_job_terminal(
        event_type="job_observed_failed",
        event_ts="2026-01-01T00:02:00Z",
        trigger_event_type="supervisor_started",
    )

    assert arbiter.last_job_status == "job_observed_failed"
    assert arbiter.consecutive_failures == 1


def test_reduce_job_terminal_succession_success_emits_handoff_observed():
    eventstore = MagicMock()
    arbiter = Arbiter(eventstore)
    arbiter.state = ArbiterState.EVALUATING
    arbiter.active_generation = 3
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

    arbiter.handle_job_terminal(
        event_type="job_observed_succeeded",
        event_ts="2026-01-01T00:02:00Z",
        trigger_event_type=TAG_CI_RESULT,
    )

    assert eventstore.append.call_args_list[-1].args[0] == GENERATION_HANDOFF_OBSERVED


def test_reduce_pause_and_resume():
    eventstore = MagicMock()
    arbiter = Arbiter(eventstore)
    arbiter.consecutive_failures = 2

    arbiter.handle_pause()
    assert arbiter.paused is True

    arbiter.handle_resume()
    assert arbiter.paused is False
    assert arbiter.consecutive_failures == 0


def test_reduce_ci_result_timestamp():
    eventstore = MagicMock()
    arbiter = Arbiter(eventstore)

    arbiter.handle_ci_result_timestamp("2026-01-01T00:03:00Z")

    assert arbiter.last_ci_result_ts == "2026-01-01T00:03:00Z"


def test_reduce_handoff_consumed_emits_evaluation_end():
    ctx = ArbiterContext(
        state=ArbiterState.EVALUATING,
        active_generation=0,
        current_candidate_pr=None,
        current_evaluation_id="eval-1",
        current_trigger="tag_ci_result",
    )

    decision = reduce_handoff_consumed(
        ctx,
        1,
        handoff=GenerationHandoffData(
            from_generation=0,
            to_generation=1,
            pr_number=None,
            repo_ref="refs/tags/gen-1",
            commit_sha="abc",
            runtime_image="",
            subscriptions=[],
            goal_context="",
            unfinished="",
            approved_changes="",
        ),
    )

    assert decision.next_state.state == ArbiterState.IDLE
    assert decision.events[-1][0] == EVALUATION_END
    assert decision.events[-1][1]["status"] == "completed"


def test_reduce_tag_ci_result_preserves_domain_state():
    """Bug 2: reduce_tag_ci_result must carry over paused/failure/timestamp domain fields."""
    ctx = replace(
        ArbiterContext(state=ArbiterState.IDLE, active_generation=2),
        paused=True,
        consecutive_failures=3,
        last_job_status="job_observed_failed",
        last_job_exit_ts="2026-01-01T00:00:00Z",
        last_ci_result_ts="2026-01-01T00:01:00Z",
    )
    payload = CIResultData(passed=True, pr_number=7, subscriptions=["tag_ci_result"])

    decision = reduce_tag_ci_result(ctx, payload)

    assert decision.next_state.state == ArbiterState.SMOKE_TESTING
    assert decision.next_state.active_generation == 2
    assert decision.next_state.paused is True
    assert decision.next_state.consecutive_failures == 3
    assert decision.next_state.last_job_status == "job_observed_failed"
    assert decision.next_state.last_job_exit_ts == "2026-01-01T00:00:00Z"
    assert decision.next_state.last_ci_result_ts == "2026-01-01T00:01:00Z"


def test_replay_job_terminal_does_not_append_events():
    """Bug 3: replay_job_terminal must update ctx state without appending to EventStore."""
    eventstore = MagicMock()
    arbiter = Arbiter(eventstore)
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

    arbiter.replay_job_terminal(
        event_type="job_observed_succeeded",
        event_ts="2026-01-01T00:02:00Z",
        trigger_event_type=TAG_CI_RESULT,
    )

    eventstore.append.assert_not_called()
    assert arbiter.last_job_status == "job_observed_succeeded"
    assert arbiter.consecutive_failures == 0


def test_replay_ci_result_timestamp_does_not_append_events():
    """Bug 3: replay_ci_result_timestamp must update ctx without appending to EventStore."""
    eventstore = MagicMock()
    arbiter = Arbiter(eventstore)

    arbiter.replay_ci_result_timestamp("2026-01-01T00:05:00Z")

    eventstore.append.assert_not_called()
    assert arbiter.last_ci_result_ts == "2026-01-01T00:05:00Z"


def test_arbiter_applies_decision_events_in_order():
    eventstore = MagicMock()
    arbiter = Arbiter(eventstore)

    arbiter.handle_tag_ci_result({"passed": True, "pr_number": 42}, 0)
    arbiter.handle_smoke_test_result(passed=False, current_gen=0, reason="smoke failed")

    assert [call.args[0] for call in eventstore.append.call_args_list] == [
        EVALUATION_STARTED,
        GENERATION_REJECTED,
        EVALUATION_END,
    ]
    assert arbiter.state == ArbiterState.IDLE
