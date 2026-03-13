from __future__ import annotations

import pytest
from pydantic import BaseModel

from palimpsest_contracts.events import (
    AGENT_INTERNAL_EVENTS,
    BRANCH_ABANDONED,
    BRANCH_MERGED,
    GENERATION_HANDOFF_OBSERVED,
    GIT_CHECKPOINT,
    GIT_WORKSPACE_READY,
    JOB_FAILED,
    JOB_STARTED,
    JOB_SUCCEEDED,
    PLAN_CREATED,
    PR_CREATED,
    TAG_CI_RESULT,
    TASK_CREATED,
    TASK_PROPOSAL,
    WORKDIR_FINALIZED,
    WORKDIR_INITIALIZED,
)
from palimpsest_contracts.models import (
    CIResultData,
    EVENT_PAYLOAD_SCHEMAS,
    EVENT_SPECS,
    EventCreate,
    EventSpec,
    get_event_spec,
    register_event_payload_schema,
)


def test_agent_internal_events_use_new_workdir_lifecycle_names():
    assert WORKDIR_INITIALIZED in AGENT_INTERNAL_EVENTS
    assert WORKDIR_FINALIZED in AGENT_INTERNAL_EVENTS
    assert JOB_STARTED in AGENT_INTERNAL_EVENTS
    assert JOB_SUCCEEDED in AGENT_INTERNAL_EVENTS
    assert JOB_FAILED in AGENT_INTERNAL_EVENTS
    assert "agent_start" not in AGENT_INTERNAL_EVENTS
    assert "agent_end" not in AGENT_INTERNAL_EVENTS
    assert "workspace_snapshot_saved" not in AGENT_INTERNAL_EVENTS


def test_workdir_initialized_payload_is_validated():
    event = EventCreate(
        source_id="agent-gen0",
        type=WORKDIR_INITIALIZED,
        data={
            "generation": 3,
            "job_id": "job-123",
            "turn_id": "turn-123",
            "workspace_ref": "refs/heads/main",
            "commit_sha": "abc123",
        },
    )

    assert event.data["workspace_ref"] == "refs/heads/main"
    assert event.data["commit_sha"] == "abc123"
    assert event.data["generation"] == 3


def test_workdir_finalized_payload_requires_outcome():
    event = EventCreate(
        source_id="agent-gen0",
        type=WORKDIR_FINALIZED,
        data={
            "generation": 3,
            "job_id": "job-123",
            "turn_id": "turn-123",
            "outcome": "committed",
            "branch": "wip/gen-3/turn-123",
            "commit_sha": "def456",
        },
    )

    assert event.data["outcome"] == "committed"
    assert event.data["branch"] == "wip/gen-3/turn-123"


def test_event_spec_registry_exposes_source_metadata_for_known_event_type():
    spec = get_event_spec(TAG_CI_RESULT)
    assert isinstance(spec, EventSpec)
    assert spec is not None
    assert spec.type == TAG_CI_RESULT
    assert spec.payload_model is CIResultData
    assert spec.source == "ci"


def test_register_event_payload_schema_rejects_duplicate_type_from_different_source():
    class DummyPayloadA(BaseModel):
        value: int = 1

    class DummyPayloadB(BaseModel):
        value: int = 2

    event_type = "__contracts_test_duplicate_type__"
    EVENT_PAYLOAD_SCHEMAS.pop(event_type, None)
    EVENT_SPECS.pop(event_type, None)

    register_event_payload_schema(event_type, DummyPayloadA, source="test.source_a")
    with pytest.raises(ValueError, match="already registered"):
        register_event_payload_schema(event_type, DummyPayloadB, source="test.source_b")

    EVENT_PAYLOAD_SCHEMAS.pop(event_type, None)
    EVENT_SPECS.pop(event_type, None)


def test_register_event_payload_schema_is_idempotent_for_same_source_and_model():
    class DummyPayload(BaseModel):
        value: int = 1

    event_type = "__contracts_test_idempotent_type__"
    EVENT_PAYLOAD_SCHEMAS.pop(event_type, None)
    EVENT_SPECS.pop(event_type, None)

    register_event_payload_schema(event_type, DummyPayload, source="test.source")
    register_event_payload_schema(event_type, DummyPayload, source="test.source")

    spec = get_event_spec(event_type)
    assert isinstance(spec, EventSpec)
    assert spec is not None
    assert spec.source == "test.source"
    assert spec.payload_model is DummyPayload

    EVENT_PAYLOAD_SCHEMAS.pop(event_type, None)
    EVENT_SPECS.pop(event_type, None)


def test_generation_handoff_observed_reuses_generation_handoff_schema():
    spec = get_event_spec(GENERATION_HANDOFF_OBSERVED)
    assert isinstance(spec, EventSpec)
    assert spec is not None
    assert spec.type == GENERATION_HANDOFF_OBSERVED
    assert spec.source == "supervisor"
    assert spec.payload_model.__name__ == "GenerationHandoffData"


def test_agent_internal_events_include_git_job_lifecycle_events():
    assert GIT_WORKSPACE_READY in AGENT_INTERNAL_EVENTS
    assert GIT_CHECKPOINT in AGENT_INTERNAL_EVENTS
    assert BRANCH_MERGED in AGENT_INTERNAL_EVENTS
    assert BRANCH_ABANDONED in AGENT_INTERNAL_EVENTS
    assert TASK_PROPOSAL not in AGENT_INTERNAL_EVENTS


def test_job_started_accepts_git_coordinates_and_flow_type():
    event = EventCreate(
        source_id="agent-gen0",
        type=JOB_STARTED,
        data={
            "turn_id": "turn-1",
            "job_id": "job-1",
            "generation": 0,
            "trigger_event_id": "evt-1",
            "agent_id": "agent-gen0",
            "git_coordinates": {
                "repo_url": "git@example.com:palimpsest-v2/agent.git",
                "source_ref": "main",
                "target_ref": "main",
            },
            "flow_type": "write",
        },
    )

    assert event.data["flow_type"] == "write"
    assert event.data["git_coordinates"]["repo_url"].endswith("/agent.git")
    assert event.data["git_coordinates"]["source_ref"] == "main"
    assert event.data["git_coordinates"]["target_ref"] == "main"


def test_git_checkpoint_payload_schema_is_validated():
    event = EventCreate(
        source_id="agent-gen0",
        type=GIT_CHECKPOINT,
        data={
            "job_id": "job-7",
            "job_branch": "job/job-7",
            "commit_sha": "abc123",
            "target_ref": "task/feature-a",
        },
    )

    assert event.data["job_id"] == "job-7"
    assert event.data["job_branch"] == "job/job-7"
    assert event.data["commit_sha"] == "abc123"
    assert event.data["target_ref"] == "task/feature-a"


def test_task_created_payload_validates_dependencies_and_git_target():
    event = EventCreate(
        source_id="plan-agent",
        type=TASK_CREATED,
        data={
            "task_id": "task-B",
            "plan_id": "plan-1",
            "description": "run regression tests",
            "dependencies": ["task-A"],
            "git_target": {
                "repo_url": "git@example.com:palimpsest-v2/supervisor.git",
                "source_ref": "task/A",
                "target_ref": "task/B",
            },
            "prompt_ref": "prompt://task/B",
            "retry_policy": {"max_attempts": 2, "backoff_seconds": 5},
        },
    )

    assert event.data["task_id"] == "task-B"
    assert event.data["dependencies"] == ["task-A"]
    assert event.data["git_target"]["source_ref"] == "task/A"
    assert event.data["git_target"]["target_ref"] == "task/B"
    assert event.data["retry_policy"]["max_attempts"] == 2


def test_task_proposal_payload_accepts_dynamic_dag_candidates():
    event = EventCreate(
        source_id="agent-gen0",
        type=TASK_PROPOSAL,
        data={
            "plan_id": "plan-1",
            "reason": "Need an extra verification step.",
            "proposed_tasks": [
                {
                    "description": "verify migration",
                    "dependencies": ["task-C"],
                    "git_target": {
                        "repo_url": "git@example.com:palimpsest-v2/runtime.git",
                        "source_ref": "task/C",
                    },
                    "prompt_ref": "prompt://verify",
                }
            ],
        },
    )

    assert event.data["plan_id"] == "plan-1"
    assert event.data["proposed_tasks"][0]["dependencies"] == ["task-C"]
    assert event.data["proposed_tasks"][0]["git_target"]["source_ref"] == "task/C"


def test_pr_created_event_spec_source_and_payload():
    spec = get_event_spec(PR_CREATED)
    assert isinstance(spec, EventSpec)
    assert spec is not None
    assert spec.source == "supervisor"

    event = EventCreate(
        source_id="supervisor",
        type=PR_CREATED,
        data={
            "plan_id": "plan-1",
            "task_id": "task-B",
            "pr_number": 42,
            "repo": "palimpsest-v2/supervisor",
            "source_branch": "task/B",
            "target_branch": "main",
        },
    )
    assert event.data["pr_number"] == 42
    assert event.data["source_branch"] == "task/B"
    assert event.data["target_branch"] == "main"


def test_plan_created_payload_is_registered():
    event = EventCreate(
        source_id="plan-agent",
        type=PLAN_CREATED,
        data={
            "plan_id": "plan-42",
            "description": "Roll out unified kernel + dag scheduling",
        },
    )

    assert event.data["plan_id"] == "plan-42"


def test_task_abandoned_and_plan_abandoned_are_registered():
    from palimpsest_contracts.events import TASK_ABANDONED, PLAN_ABANDONED
    from palimpsest_contracts.models import TaskAbandonedData

    task_spec = get_event_spec(TASK_ABANDONED)
    assert task_spec is not None
    assert task_spec.source == "plan_agent"
    assert task_spec.payload_model is TaskAbandonedData

    plan_spec = get_event_spec(PLAN_ABANDONED)
    assert plan_spec is not None
    assert plan_spec.source == "supervisor"

    event = EventCreate(
        source_id="plan-agent",
        type=TASK_ABANDONED,
        data={"task_id": "task-1", "plan_id": "plan-1", "reason": "replan"},
    )
    assert event.data["task_id"] == "task-1"
    assert event.data["reason"] == "replan"
