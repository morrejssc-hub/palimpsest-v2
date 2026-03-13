from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, Callable

from palimpsest_contracts.events import JOB_FAILED, JOB_STARTED, JOB_SUCCEEDED, WORKDIR_FINALIZED, WORKDIR_INITIALIZED
from palimpsest_contracts.models import JobLifecycleData, WorkdirFinalizedData, WorkdirInitializedData


class AgentProcessState(StrEnum):
    WORKSPACE_INIT = "workspace_init"
    CONTEXT_BUILD = "context_build"
    EXECUTING = "executing"
    WORKSPACE_COMMIT = "workspace_commit"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class InvalidLifecycleTransitionError(ValueError):
    """Raised when a lifecycle reducer receives an invalid transition."""


@dataclass(frozen=True, slots=True)
class LifecycleDecision:
    next_state: "AgentLifecycleContext"
    events: tuple[tuple[str, dict], ...] = ()
    side_effects: tuple[Callable[[], None], ...] = ()


@dataclass(frozen=True, slots=True)
class LifecycleProtocol:
    transitions: dict[AgentProcessState, frozenset[AgentProcessState]]
    produced_events: dict[tuple[AgentProcessState, AgentProcessState], tuple[str, ...]]


AGENT_LIFECYCLE_PROTOCOL = LifecycleProtocol(
    transitions={
        AgentProcessState.WORKSPACE_INIT: frozenset({AgentProcessState.CONTEXT_BUILD, AgentProcessState.FAILED}),
        AgentProcessState.CONTEXT_BUILD: frozenset({AgentProcessState.EXECUTING, AgentProcessState.FAILED}),
        AgentProcessState.EXECUTING: frozenset({AgentProcessState.WORKSPACE_COMMIT, AgentProcessState.FAILED}),
        AgentProcessState.WORKSPACE_COMMIT: frozenset({AgentProcessState.SUCCEEDED, AgentProcessState.FAILED}),
    },
    produced_events={
        (AgentProcessState.WORKSPACE_INIT, AgentProcessState.CONTEXT_BUILD): (WORKDIR_INITIALIZED,),
        (AgentProcessState.WORKSPACE_COMMIT, AgentProcessState.SUCCEEDED): (
            WORKDIR_FINALIZED,
            JOB_SUCCEEDED,
        ),
        (AgentProcessState.CONTEXT_BUILD, AgentProcessState.FAILED): (JOB_FAILED,),
        (AgentProcessState.EXECUTING, AgentProcessState.FAILED): (JOB_FAILED,),
        (AgentProcessState.WORKSPACE_COMMIT, AgentProcessState.FAILED): (JOB_FAILED,),
        (AgentProcessState.WORKSPACE_INIT, AgentProcessState.FAILED): (JOB_FAILED,),
    },
)


@dataclass(frozen=True, slots=True)
class AgentLifecycleContext:
    state: AgentProcessState
    generation: int
    agent_id: str
    trigger_event_id: str
    turn_id: str
    job_id: str
    workspace_ref: str = ""
    workspace_commit_sha: str = ""
    git_coordinates: dict[str, Any] | None = None
    flow_type: str | None = None
    last_active_phase: AgentProcessState = AgentProcessState.WORKSPACE_INIT

    @classmethod
    def initial(
        cls,
        *,
        generation: int,
        agent_id: str,
        trigger_event_id: str,
        turn_id: str,
        job_id: str,
        workspace_ref: str = "",
        workspace_commit_sha: str = "",
        git_coordinates: dict[str, Any] | None = None,
        flow_type: str | None = None,
    ) -> "AgentLifecycleContext":
        return cls(
            state=AgentProcessState.WORKSPACE_INIT,
            generation=generation,
            agent_id=agent_id,
            trigger_event_id=trigger_event_id,
            turn_id=turn_id,
            job_id=job_id,
            workspace_ref=workspace_ref,
            workspace_commit_sha=workspace_commit_sha,
            git_coordinates=git_coordinates,
            flow_type=flow_type,
        )

    def transition_to(self, next_state: AgentProcessState) -> "AgentLifecycleContext":
        _ensure_transition(self.state, next_state)
        last_active_phase = self.last_active_phase
        if next_state not in {AgentProcessState.SUCCEEDED, AgentProcessState.FAILED}:
            last_active_phase = next_state
        return replace(self, state=next_state, last_active_phase=last_active_phase)


def _ensure_transition(from_state: AgentProcessState, to_state: AgentProcessState) -> None:
    allowed = AGENT_LIFECYCLE_PROTOCOL.transitions.get(from_state, frozenset())
    if to_state not in allowed:
        raise InvalidLifecycleTransitionError(f"Invalid transition: {from_state} -> {to_state}")


def _job_payload(
    ctx: AgentLifecycleContext,
    *,
    phase: AgentProcessState,
    detail: str = "",
    final_output: str = "",
    git_result: dict[str, Any] | None = None,
    git_state: dict[str, Any] | None = None,
) -> dict:
    return JobLifecycleData(
        turn_id=ctx.turn_id,
        job_id=ctx.job_id,
        generation=ctx.generation,
        trigger_event_id=ctx.trigger_event_id,
        agent_id=ctx.agent_id,
        phase=str(phase),
        detail=detail,
        final_output=final_output,
        git_coordinates=ctx.git_coordinates,
        flow_type=ctx.flow_type,
        git_result=git_result,
        git_state=git_state,
    ).model_dump(exclude_none=True)


def reduce_start(ctx: AgentLifecycleContext) -> LifecycleDecision:
    return LifecycleDecision(
        next_state=ctx,
        events=((JOB_STARTED, _job_payload(ctx, phase=AgentProcessState.WORKSPACE_INIT)),),
    )


def reduce_begin_context_build(ctx: AgentLifecycleContext) -> LifecycleDecision:
    next_ctx = ctx.transition_to(AgentProcessState.CONTEXT_BUILD)
    repo_url = ""
    if ctx.git_coordinates and isinstance(ctx.git_coordinates, dict):
        repo_url = ctx.git_coordinates.get("repo_url", "")
    payload = WorkdirInitializedData(
        generation=ctx.generation,
        job_id=ctx.job_id,
        turn_id=ctx.turn_id,
        workspace_ref=ctx.workspace_ref,
        commit_sha=ctx.workspace_commit_sha,
        repo=repo_url,
    )
    return LifecycleDecision(next_state=next_ctx, events=((WORKDIR_INITIALIZED, payload.model_dump()),))


def reduce_begin_executing(ctx: AgentLifecycleContext) -> LifecycleDecision:
    return LifecycleDecision(next_state=ctx.transition_to(AgentProcessState.EXECUTING))


def reduce_begin_workspace_commit(ctx: AgentLifecycleContext) -> LifecycleDecision:
    return LifecycleDecision(next_state=ctx.transition_to(AgentProcessState.WORKSPACE_COMMIT))


def reduce_succeed(
    ctx: AgentLifecycleContext,
    *,
    final_output: str = "",
    detail: str = "",
    outcome: str = "no_change",
    branch: str = "",
    commit_sha: str = "",
    git_result: dict[str, Any] | None = None,
) -> LifecycleDecision:
    next_ctx = ctx.transition_to(AgentProcessState.SUCCEEDED)
    finalized = WorkdirFinalizedData(
        generation=ctx.generation,
        job_id=ctx.job_id,
        turn_id=ctx.turn_id,
        outcome=outcome,
        branch=branch,
        commit_sha=commit_sha,
        detail=detail,
    )
    succeeded = _job_payload(
        ctx,
        phase=AgentProcessState.WORKSPACE_COMMIT,
        detail=detail,
        final_output=final_output,
        git_result=git_result,
    )
    return LifecycleDecision(
        next_state=next_ctx,
        events=((WORKDIR_FINALIZED, finalized.model_dump()), (JOB_SUCCEEDED, succeeded)),
    )


def reduce_fail(
    ctx: AgentLifecycleContext,
    error: BaseException,
    *,
    detail: str = "",
    final_output: str = "",
    git_state: dict[str, Any] | None = None,
) -> LifecycleDecision:
    rendered_detail = detail or str(error)
    rendered_output = final_output or str(error)
    failed_from = ctx.last_active_phase if ctx.state == AgentProcessState.FAILED else ctx.state
    next_ctx = ctx.transition_to(AgentProcessState.FAILED)
    failed = _job_payload(
        ctx,
        phase=failed_from,
        detail=rendered_detail,
        final_output=rendered_output,
        git_state=git_state,
    )
    return LifecycleDecision(next_state=next_ctx, events=((JOB_FAILED, failed),))


@dataclass(slots=True)
class AgentLifecycle:
    client: object
    generation: int
    agent_id: str
    trigger_event_id: str
    turn_id: str
    job_id: str
    workspace_ref: str = ""
    workspace_commit_sha: str = ""
    git_coordinates: dict[str, Any] | None = None
    flow_type: str | None = None
    _ctx: AgentLifecycleContext = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._ctx = AgentLifecycleContext.initial(
            generation=self.generation,
            agent_id=self.agent_id,
            trigger_event_id=self.trigger_event_id,
            turn_id=self.turn_id,
            job_id=self.job_id,
            workspace_ref=self.workspace_ref,
            workspace_commit_sha=self.workspace_commit_sha,
            git_coordinates=self.git_coordinates,
            flow_type=self.flow_type,
        )
        self._apply(reduce_start(self._ctx))

    @property
    def state(self) -> str:
        return str(self._ctx.state)

    def _apply(self, decision: LifecycleDecision) -> None:
        self._ctx = decision.next_state
        for event_type, payload in decision.events:
            self.client.append(event_type, payload)
        for side_effect in decision.side_effects:
            side_effect()

    def begin_context_build(self) -> None:
        self._apply(reduce_begin_context_build(self._ctx))

    def begin_executing(self) -> None:
        self._apply(reduce_begin_executing(self._ctx))

    def begin_workspace_commit(self) -> None:
        self._apply(reduce_begin_workspace_commit(self._ctx))

    def succeed(
        self,
        *,
        final_output: str = "",
        detail: str = "",
        outcome: str = "no_change",
        branch: str = "",
        commit_sha: str = "",
        git_result: dict[str, Any] | None = None,
    ) -> None:
        self._apply(
            reduce_succeed(
                self._ctx,
                final_output=final_output,
                detail=detail,
                outcome=outcome,
                branch=branch,
                commit_sha=commit_sha,
                git_result=git_result,
            )
        )

    def fail(
        self,
        error: BaseException,
        *,
        detail: str = "",
        final_output: str = "",
        git_state: dict[str, Any] | None = None,
    ) -> None:
        self._apply(reduce_fail(self._ctx, error, detail=detail, final_output=final_output, git_state=git_state))
