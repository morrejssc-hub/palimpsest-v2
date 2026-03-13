"""Shared data models for Palimpsest contracts."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Optional, TypeAlias
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .events import (
    BRANCH_ABANDONED,
    BRANCH_MERGED,
    COMMIT_CI_RESULT,
    CI_RESULT,
    EVALUATION_END,
    EVALUATION_STARTED,
    GENERATION_EVALUATION,
    GENERATION_HANDOFF,
    GENERATION_HANDOFF_OBSERVED,
    GENERATION_REJECTED,
    GIT_CHECKPOINT,
    GIT_WORKSPACE_READY,
    JOB_FAILURE,
    JOB_FAILED,
    JOB_OBSERVED_FAILED,
    JOB_OBSERVED_SUCCEEDED,
    JOB_STARTED,
    JOB_SUCCEEDED,
    LLM_RESPONSE,
    OPERATOR_INTERVENTION,
    OPERATOR_INTERVENTION_ENDED,
    OPERATOR_INTERVENTION_STARTED,
    PLAN_ABANDONED,
    PLAN_COMPLETED,
    PLAN_CREATED,
    PLAN_FAILED,
    PR_CLOSED,
    PR_CREATED,
    PR_MERGED,
    SUPERVISOR_CHECKPOINT,
    SUPERVISOR_PAUSED,
    SUPERVISOR_RECOVERY_FAILED,
    SUPERVISOR_STARTED,
    SUPERVISOR_STATE_REBUILT,
    TAG_CI_RESULT,
    TASK_ABANDONED,
    TASK_COMPLETED,
    TASK_CREATED,
    TASK_FAILED,
    TASK_PROPOSAL,
    TURN_DISPATCHED,
    WORKDIR_FINALIZED,
    WORKDIR_INITIALIZED,
    WORKSPACE_SNAPSHOT_SAVED,
)


EventPayloadModel: TypeAlias = type[BaseModel]
EVENT_PAYLOAD_SCHEMAS: dict[str, EventPayloadModel] = {}


@dataclass(frozen=True, slots=True)
class EventSpec:
    type: str
    payload_model: EventPayloadModel
    source: str
    consumers: tuple[str, ...] = ()


EVENT_SPECS: dict[str, EventSpec] = {}


def _normalize_non_empty(value: str, *, field_name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field_name} must be a non-empty string.")
    return normalized


def _normalize_consumers(consumers: Iterable[str] | None) -> tuple[str, ...]:
    if consumers is None:
        return ()
    normalized: list[str] = []
    for consumer in consumers:
        name = _normalize_non_empty(str(consumer), field_name="consumer")
        normalized.append(name)
    return tuple(normalized)


def register_event_payload_schema(
    event_type: str,
    payload_model: EventPayloadModel,
    *,
    source: str = "unknown",
    consumers: Iterable[str] | None = None,
) -> None:
    """Register schema for an event payload type.

    This registry is intentionally simple: add one model class and one
    registration call to enable automatic validation in EventCreate.
    """
    normalized_type = _normalize_non_empty(event_type, field_name="event_type")
    normalized_source = _normalize_non_empty(source, field_name="source")
    normalized_consumers = _normalize_consumers(consumers)

    existing = EVENT_SPECS.get(normalized_type)
    if existing is not None:
        if existing.source != normalized_source:
            raise ValueError(
                f"event_type '{normalized_type}' is already registered under source "
                f"'{existing.source}', cannot register under '{normalized_source}'."
            )
        if existing.payload_model is not payload_model:
            raise ValueError(
                f"event_type '{normalized_type}' is already registered with payload "
                f"model '{existing.payload_model.__name__}', cannot replace with "
                f"'{payload_model.__name__}'."
            )
        if existing.consumers != normalized_consumers:
            raise ValueError(
                f"event_type '{normalized_type}' is already registered with consumers "
                f"{existing.consumers}, cannot replace with {normalized_consumers}."
            )
        return

    spec = EventSpec(
        type=normalized_type,
        payload_model=payload_model,
        source=normalized_source,
        consumers=normalized_consumers,
    )
    EVENT_SPECS[normalized_type] = spec
    EVENT_PAYLOAD_SCHEMAS[normalized_type] = payload_model


def get_event_spec(event_type: str) -> EventSpec | None:
    normalized_type = event_type.strip()
    if not normalized_type:
        return None
    return EVENT_SPECS.get(normalized_type)


def validate_event_payload(event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    spec = get_event_spec(event_type)
    if spec is None:
        return payload
    validated = spec.payload_model.model_validate(payload)
    return validated.model_dump()


@dataclass
class Event:
    id: str
    source_id: str
    type: str
    ts: str
    data: dict[str, Any]
    session_id: Optional[str] = None


class SourceRegistration(BaseModel):
    id: str
    kind: str = "agent"
    metadata: dict[str, Any] = Field(default_factory=dict)


class SourceCreate(SourceRegistration):
    pass


class SourceResponse(BaseModel):
    id: str
    kind: str
    metadata: dict[str, Any]
    registered_at: datetime

    model_config = ConfigDict(from_attributes=True)


class LLMResponseData(BaseModel):
    model: str = Field(min_length=1)
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    latency_ms: int | None = Field(default=None, ge=0)
    cost: float | None = Field(default=None, ge=0)
    content_preview: str = ""
    turn: int | None = Field(default=None, ge=0)


class EventCreate(BaseModel):
    source_id: str
    type: str = Field(min_length=1)
    data: dict[str, Any] = Field(default_factory=dict)
    session_id: UUID | None = None

    @model_validator(mode="after")
    def validate_type_specific_payload(self):
        self.data = validate_event_payload(self.type, self.data)
        return self


class EventResponse(BaseModel):
    id: UUID
    source_id: str
    type: str
    ts: datetime
    data: dict[str, Any]
    session_id: UUID | None = None

    model_config = ConfigDict(from_attributes=True)


class WebhookRegistration(BaseModel):
    url: str
    event_types: list[str]
    secret: str | None = None


class WebhookCreate(WebhookRegistration):
    pass


class WebhookResponse(BaseModel):
    id: UUID
    url: str
    event_types: list[str]
    secret: str | None = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CIResultData(BaseModel):
    passed: bool = False
    pr_number: int | None = None
    branch: str = ""
    repo_ref: str = ""
    commit_sha: str = ""
    runtime_image: str = ""
    subscriptions: list[str] = Field(default_factory=list)
    test_output: str = ""
    build_log: str = ""

    @model_validator(mode="before")
    @classmethod
    def accept_success_alias(cls, value: Any) -> Any:
        if isinstance(value, dict) and "passed" not in value and "success" in value:
            value = dict(value)
            value["passed"] = value["success"]
        return value


class GenerationEvaluationData(BaseModel):
    approved: bool
    reason: str = ""
    repo_ref: str = ""
    commit_sha: str = ""


class EvaluationStartedData(BaseModel):
    evaluation_id: str
    generation: int
    trigger: str = "tag_ci_result"
    pr_number: int | None = None
    repo_ref: str = ""
    commit_sha: str = ""


class EvaluationEndData(BaseModel):
    evaluation_id: str
    generation: int
    status: str = ""
    reason: str = ""
    repo_ref: str = ""
    commit_sha: str = ""
    trigger: str = ""
    pr_number: int | None = None


class GenerationRejectedData(BaseModel):
    reason: str = ""
    pr_number: int | None = None
    repo_ref: str = ""
    commit_sha: str = ""


class GenerationHandoffData(BaseModel):
    from_generation: int
    to_generation: int
    pr_number: int | None = None
    repo_ref: str = ""
    commit_sha: str = ""
    runtime_image: str = ""
    subscriptions: list[str] = Field(default_factory=list)
    goal_context: str = ""
    unfinished: str = ""
    approved_changes: str = ""


class JobFailureData(BaseModel):
    job_id: str
    generation: int


class SupervisorStartedData(BaseModel):
    startup_id: str


class SupervisorStateRebuiltData(BaseModel):
    startup_id: str
    active_generation: int
    subscriptions: list[str] = Field(default_factory=list)
    pending_turn_ids: list[str] = Field(default_factory=list)


class GitCoordinatesData(BaseModel):
    repo_url: str = ""
    source_ref: str = ""
    target_ref: str | None = None


class TurnDispatchedData(BaseModel):
    turn_id: str
    job_id: str
    generation: int
    trigger_event_id: str
    trigger_event_type: str = ""
    agent_id: str
    workspace_ref: str = ""
    runtime_image: str = ""
    startup_id: str = ""
    attempt: int = 1
    task_id: str | None = None
    plan_id: str | None = None
    git_coordinates: GitCoordinatesData | None = None


class JobGitResultData(BaseModel):
    job_branch: str = ""
    last_commit_sha: str = ""
    target_ref_sha: str = ""


class JobGitStateData(BaseModel):
    job_branch: str = ""
    last_pushed_sha: str = ""


class JobLifecycleData(BaseModel):
    turn_id: str
    job_id: str
    generation: int
    trigger_event_id: str
    agent_id: str
    phase: str = ""
    detail: str = ""
    final_output: str = ""
    startup_id: str = ""
    attempt: int = 1
    git_coordinates: GitCoordinatesData | None = None
    flow_type: str | None = None
    git_result: JobGitResultData | None = None
    git_state: JobGitStateData | None = None


class GitWorkspaceReadyData(BaseModel):
    repo_url: str = ""
    source_ref: str = ""
    target_ref: str | None = None
    job_branch: str = ""
    base_sha: str = ""
    read_only: bool = False


class GitCheckpointData(BaseModel):
    job_id: str = ""
    job_branch: str = ""
    commit_sha: str = ""
    target_ref: str = ""


class BranchMergedData(BaseModel):
    job_branch: str = ""
    target_ref: str = ""
    target_ref_sha: str = ""


class BranchAbandonedData(BaseModel):
    job_branch: str = ""
    last_pushed_sha: str = ""
    reason: str = ""


class GitTargetData(BaseModel):
    repo_url: str = ""
    source_ref: str = ""
    target_ref: str | None = None


class RetryPolicyData(BaseModel):
    max_attempts: int = Field(default=1, ge=1)
    backoff_seconds: int = Field(default=0, ge=0)


class PlanCreatedData(BaseModel):
    plan_id: str
    description: str = ""


class PlanTerminalData(BaseModel):
    plan_id: str
    reason: str = ""


class TaskCreatedData(BaseModel):
    task_id: str
    plan_id: str
    description: str = ""
    dependencies: list[str] = Field(default_factory=list)
    git_target: GitTargetData
    prompt_ref: str = ""
    retry_policy: RetryPolicyData = Field(default_factory=RetryPolicyData)


class TaskCompletedData(BaseModel):
    task_id: str
    plan_id: str
    git_result: JobGitResultData | None = None


class TaskFailedData(BaseModel):
    task_id: str
    plan_id: str
    reason: str = ""


class TaskAbandonedData(BaseModel):
    task_id: str
    plan_id: str
    reason: str = ""


class ProposedTaskData(BaseModel):
    description: str = ""
    dependencies: list[str] = Field(default_factory=list)
    git_target: GitTargetData
    prompt_ref: str = ""
    retry_policy: RetryPolicyData = Field(default_factory=RetryPolicyData)


class TaskProposalData(BaseModel):
    plan_id: str
    proposed_tasks: list[ProposedTaskData] = Field(default_factory=list)
    reason: str = ""


class PREventData(BaseModel):
    plan_id: str = ""
    task_id: str = ""
    pr_number: int | None = None
    repo: str = ""
    source_branch: str = ""
    target_branch: str = ""
    url: str = ""
    detail: str = ""


class WorkdirInitializedData(BaseModel):
    generation: int = 0
    job_id: str = ""
    turn_id: str = ""
    workspace_ref: str = ""
    commit_sha: str = ""
    repo: str = ""


class WorkdirFinalizedData(BaseModel):
    generation: int = 0
    job_id: str = ""
    turn_id: str = ""
    outcome: str = ""
    branch: str = ""
    commit_sha: str = ""
    detail: str = ""


class WorkspaceSnapshotSavedData(BaseModel):
    mode: str = ""
    branch: str = ""
    commit_sha: str = ""
    generation: int = 0
    turn_id: str = ""
    job_id: str = ""


class SupervisorRecoveryFailedData(BaseModel):
    startup_id: str
    active_generation: int
    failed_attempts: int = 0
    reason: str = ""


class SupervisorCheckpointData(BaseModel):
    startup_id: str
    active_generation: int
    active_job_ids: list[str] = Field(default_factory=list)
    consecutive_failures: int = 0
    last_job_status: str = ""
    last_job_exit_ts: str = ""
    idle_seconds: int = 0
    action: str = "none"


class SupervisorPausedData(BaseModel):
    startup_id: str
    active_generation: int
    consecutive_failures: int = 0
    reason: str = ""


class OperatorInterventionData(BaseModel):
    instruction: str = Field(min_length=1)
    purpose: str = "manual_intervention"
    requested_by: str = "operator"
    target_generation: int | None = Field(default=None, ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class OperatorInterventionStartedData(BaseModel):
    intervention_event_id: str
    generation: int
    turn_id: str
    job_id: str
    trigger_event_type: str = OPERATOR_INTERVENTION
    requested_by: str = "operator"
    purpose: str = "manual_intervention"


class OperatorInterventionEndedData(BaseModel):
    intervention_event_id: str
    generation: int
    turn_id: str
    job_id: str
    status: str
    terminal_event_type: str = ""
    terminal_event_id: str = ""
    detail: str = ""
    final_output: str = ""


def register_default_event_payload_schemas() -> None:
    """Register built-in event payload schemas.

    New event payload model onboarding flow:
    1. Define `YourEventData(BaseModel)`.
    2. Register once in this function.
    """
    register_event_payload_schema(LLM_RESPONSE, LLMResponseData, source="agent")
    register_event_payload_schema(COMMIT_CI_RESULT, CIResultData, source="ci")
    register_event_payload_schema(CI_RESULT, CIResultData, source="ci")
    register_event_payload_schema(TAG_CI_RESULT, CIResultData, source="ci")
    register_event_payload_schema(EVALUATION_STARTED, EvaluationStartedData, source="succession")
    register_event_payload_schema(EVALUATION_END, EvaluationEndData, source="succession")
    register_event_payload_schema(GENERATION_EVALUATION, GenerationEvaluationData, source="succession")
    register_event_payload_schema(GENERATION_HANDOFF, GenerationHandoffData, source="succession")
    register_event_payload_schema(GENERATION_HANDOFF_OBSERVED, GenerationHandoffData, source="supervisor")
    register_event_payload_schema(GENERATION_REJECTED, GenerationRejectedData, source="succession")
    register_event_payload_schema(JOB_FAILURE, JobFailureData, source="runtime")
    register_event_payload_schema(SUPERVISOR_STARTED, SupervisorStartedData, source="supervisor")
    register_event_payload_schema(SUPERVISOR_STATE_REBUILT, SupervisorStateRebuiltData, source="supervisor")
    register_event_payload_schema(TURN_DISPATCHED, TurnDispatchedData, source="supervisor")
    register_event_payload_schema(JOB_STARTED, JobLifecycleData, source="agent")
    register_event_payload_schema(JOB_SUCCEEDED, JobLifecycleData, source="agent")
    register_event_payload_schema(JOB_FAILED, JobLifecycleData, source="agent")
    register_event_payload_schema(JOB_OBSERVED_SUCCEEDED, JobLifecycleData, source="supervisor")
    register_event_payload_schema(JOB_OBSERVED_FAILED, JobLifecycleData, source="supervisor")
    register_event_payload_schema(WORKDIR_INITIALIZED, WorkdirInitializedData, source="agent")
    register_event_payload_schema(WORKDIR_FINALIZED, WorkdirFinalizedData, source="agent")
    register_event_payload_schema(GIT_WORKSPACE_READY, GitWorkspaceReadyData, source="agent")
    register_event_payload_schema(GIT_CHECKPOINT, GitCheckpointData, source="agent")
    register_event_payload_schema(BRANCH_MERGED, BranchMergedData, source="agent")
    register_event_payload_schema(BRANCH_ABANDONED, BranchAbandonedData, source="agent")
    register_event_payload_schema(WORKSPACE_SNAPSHOT_SAVED, WorkspaceSnapshotSavedData, source="agent")
    register_event_payload_schema(SUPERVISOR_RECOVERY_FAILED, SupervisorRecoveryFailedData, source="supervisor")
    register_event_payload_schema(SUPERVISOR_CHECKPOINT, SupervisorCheckpointData, source="supervisor")
    register_event_payload_schema(SUPERVISOR_PAUSED, SupervisorPausedData, source="supervisor")
    register_event_payload_schema(OPERATOR_INTERVENTION, OperatorInterventionData, source="operator")
    register_event_payload_schema(OPERATOR_INTERVENTION_STARTED, OperatorInterventionStartedData, source="supervisor")
    register_event_payload_schema(OPERATOR_INTERVENTION_ENDED, OperatorInterventionEndedData, source="supervisor")
    register_event_payload_schema(PLAN_CREATED, PlanCreatedData, source="plan_agent")
    register_event_payload_schema(PLAN_COMPLETED, PlanTerminalData, source="supervisor")
    register_event_payload_schema(PLAN_FAILED, PlanTerminalData, source="supervisor")
    register_event_payload_schema(TASK_CREATED, TaskCreatedData, source="plan_agent")
    register_event_payload_schema(TASK_COMPLETED, TaskCompletedData, source="supervisor")
    register_event_payload_schema(TASK_FAILED, TaskFailedData, source="supervisor")
    register_event_payload_schema(TASK_ABANDONED, TaskAbandonedData, source="plan_agent")
    register_event_payload_schema(PLAN_ABANDONED, PlanTerminalData, source="supervisor")
    register_event_payload_schema(TASK_PROPOSAL, TaskProposalData, source="agent")
    register_event_payload_schema(PR_CREATED, PREventData, source="supervisor")
    register_event_payload_schema(PR_MERGED, PREventData, source="supervisor")
    register_event_payload_schema(PR_CLOSED, PREventData, source="supervisor")


register_default_event_payload_schemas()
