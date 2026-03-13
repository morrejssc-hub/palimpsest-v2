from __future__ import annotations

from unittest.mock import MagicMock

from palimpsest_contracts.events import JOB_FAILED, JOB_STARTED, JOB_SUCCEEDED, WORKDIR_FINALIZED, WORKDIR_INITIALIZED

from agent.lifecycle import (
    AGENT_LIFECYCLE_PROTOCOL,
    AgentLifecycle,
    AgentLifecycleContext,
    AgentProcessState,
    reduce_begin_context_build,
    reduce_fail,
    reduce_start,
    reduce_succeed,
)


def test_agent_lifecycle_protocol_declares_boundary_transitions():
    assert AGENT_LIFECYCLE_PROTOCOL.transitions[AgentProcessState.WORKSPACE_INIT] == frozenset(
        {AgentProcessState.CONTEXT_BUILD, AgentProcessState.FAILED}
    )
    assert AGENT_LIFECYCLE_PROTOCOL.produced_events[(AgentProcessState.WORKSPACE_INIT, AgentProcessState.CONTEXT_BUILD)] == (
        WORKDIR_INITIALIZED,
    )
    assert AGENT_LIFECYCLE_PROTOCOL.produced_events[(AgentProcessState.WORKSPACE_COMMIT, AgentProcessState.SUCCEEDED)] == (
        WORKDIR_FINALIZED,
        JOB_SUCCEEDED,
    )


def test_reduce_start_emits_job_started():
    ctx = AgentLifecycleContext.initial(
        generation=2,
        agent_id="agent-gen2",
        trigger_event_id="evt-2",
        turn_id="turn-2",
        job_id="job-2",
        workspace_ref="refs/heads/main",
        workspace_commit_sha="abc123",
    )

    decision = reduce_start(ctx)

    assert decision.next_state == ctx
    assert decision.events == (
        (
            JOB_STARTED,
            {
                "turn_id": "turn-2",
                "job_id": "job-2",
                "generation": 2,
                "trigger_event_id": "evt-2",
                "agent_id": "agent-gen2",
                "phase": "workspace_init",
                "detail": "",
                "final_output": "",
                "startup_id": "",
                "attempt": 1,
            },
        ),
    )


def test_reduce_start_emits_job_started_with_git_coordinates_when_present():
    ctx = AgentLifecycleContext.initial(
        generation=4,
        agent_id="agent-gen4",
        trigger_event_id="evt-4",
        turn_id="turn-4",
        job_id="job-4",
        workspace_ref="refs/heads/main",
        workspace_commit_sha="abc123",
        git_coordinates={
            "repo_url": "git@example.com:palimpsest-v2/agent.git",
            "source_ref": "main",
            "target_ref": "task/4",
        },
        flow_type="write",
    )

    decision = reduce_start(ctx)
    payload = decision.events[0][1]
    assert payload["git_coordinates"]["target_ref"] == "task/4"
    assert payload["flow_type"] == "write"


def test_reduce_begin_context_build_emits_workdir_initialized():
    ctx = AgentLifecycleContext.initial(
        generation=2,
        agent_id="agent-gen2",
        trigger_event_id="evt-2",
        turn_id="turn-2",
        job_id="job-2",
        workspace_ref="refs/heads/main",
        workspace_commit_sha="abc123",
    )

    decision = reduce_begin_context_build(ctx)

    assert decision.next_state.state == AgentProcessState.CONTEXT_BUILD
    assert decision.next_state.last_active_phase == AgentProcessState.CONTEXT_BUILD
    assert decision.events == (
        (
            WORKDIR_INITIALIZED,
            {
                "generation": 2,
                "job_id": "job-2",
                "turn_id": "turn-2",
                "workspace_ref": "refs/heads/main",
                "commit_sha": "abc123",
                "repo": "",
            },
        ),
    )


def test_reduce_begin_context_build_includes_repo_from_git_coordinates():
    """workdir_initialized must carry the repo_url when git_coordinates is present (spec §1.4)."""
    ctx = AgentLifecycleContext.initial(
        generation=3,
        agent_id="agent-gen3",
        trigger_event_id="evt-3",
        turn_id="turn-3",
        job_id="job-3",
        workspace_ref="main",
        workspace_commit_sha="def456",
        git_coordinates={
            "repo_url": "git@example.com:palimpsest-v2/agent.git",
            "source_ref": "main",
            "target_ref": "task/99",
        },
        flow_type="write",
    )

    decision = reduce_begin_context_build(ctx)

    payload = decision.events[0][1]
    assert payload["repo"] == "git@example.com:palimpsest-v2/agent.git", (
        "workdir_initialized must carry repo_url from git_coordinates per spec §1.4"
    )


def test_reduce_succeed_emits_finalization_events():
    ctx = (
        AgentLifecycleContext.initial(
            generation=2,
            agent_id="agent-gen2",
            trigger_event_id="evt-2",
            turn_id="turn-2",
            job_id="job-2",
            workspace_ref="refs/heads/main",
            workspace_commit_sha="abc123",
        )
        .transition_to(AgentProcessState.CONTEXT_BUILD)
        .transition_to(AgentProcessState.EXECUTING)
        .transition_to(AgentProcessState.WORKSPACE_COMMIT)
    )

    decision = reduce_succeed(ctx, final_output="done", detail="clean")

    assert decision.next_state.state == AgentProcessState.SUCCEEDED
    assert [event_type for event_type, _payload in decision.events] == [
        WORKDIR_FINALIZED,
        JOB_SUCCEEDED,
    ]
    assert decision.events[-1][1]["phase"] == "workspace_commit"


def test_reduce_fail_records_last_active_phase():
    ctx = AgentLifecycleContext.initial(
        generation=1,
        agent_id="agent-gen1",
        trigger_event_id="evt-1",
        turn_id="turn-1",
        job_id="job-1",
        workspace_ref="refs/heads/main",
        workspace_commit_sha="abc123",
    ).transition_to(AgentProcessState.CONTEXT_BUILD)

    decision = reduce_fail(ctx, RuntimeError("boom"))

    assert decision.next_state.state == AgentProcessState.FAILED
    assert decision.events == (
        (
            JOB_FAILED,
            {
                "turn_id": "turn-1",
                "job_id": "job-1",
                "generation": 1,
                "trigger_event_id": "evt-1",
                "agent_id": "agent-gen1",
                "phase": "context_build",
                "detail": "boom",
                "final_output": "boom",
                "startup_id": "",
                "attempt": 1,
            },
        ),
    )


def test_agent_lifecycle_emits_process_boundary_events_in_order():
    client = MagicMock()

    lifecycle = AgentLifecycle(
        client=client,
        generation=2,
        agent_id="agent-gen2",
        trigger_event_id="evt-2",
        turn_id="turn-2",
        job_id="job-2",
        workspace_ref="refs/heads/main",
        workspace_commit_sha="abc123",
    )

    lifecycle.begin_context_build()
    lifecycle.begin_executing()
    lifecycle.begin_workspace_commit()
    lifecycle.succeed(final_output="done", detail="clean")

    event_types = [call.args[0] for call in client.append.call_args_list]
    assert event_types == [
        JOB_STARTED,
        WORKDIR_INITIALIZED,
        WORKDIR_FINALIZED,
        JOB_SUCCEEDED,
    ]


def test_agent_lifecycle_failure_records_failed_phase():
    client = MagicMock()

    lifecycle = AgentLifecycle(
        client=client,
        generation=1,
        agent_id="agent-gen1",
        trigger_event_id="evt-1",
        turn_id="turn-1",
        job_id="job-1",
        workspace_ref="refs/heads/main",
        workspace_commit_sha="abc123",
    )

    lifecycle.begin_context_build()
    lifecycle.fail(RuntimeError("boom"))

    failed_call = client.append.call_args_list[-1]
    assert failed_call.args[0] == JOB_FAILED
    assert failed_call.args[1]["phase"] == "context_build"
