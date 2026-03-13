"""Declarative event-driven arbiter for generation succession protocol."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Callable, Optional
from uuid import uuid4

import httpx
from palimpsest_contracts.client import EventStoreClient
from palimpsest_contracts.events import (
    EVALUATION_END,
    EVALUATION_STARTED,
    GENERATION_EVALUATION,
    GENERATION_HANDOFF,
    GENERATION_HANDOFF_OBSERVED,
    GENERATION_REJECTED,
    JOB_FAILED,
    JOB_OBSERVED_FAILED,
    JOB_OBSERVED_SUCCEEDED,
    JOB_SUCCEEDED,
    TAG_CI_RESULT,
)
from palimpsest_contracts.models import (
    CIResultData,
    EvaluationEndData,
    EvaluationStartedData,
    GenerationEvaluationData,
    GenerationHandoffData,
    GenerationRejectedData,
)

logger = logging.getLogger(__name__)
FAILURE_TERMINAL_EVENTS = frozenset({JOB_FAILED, JOB_OBSERVED_FAILED})
SUCCESSION_TRIGGER_EVENTS = frozenset({TAG_CI_RESULT})


class ArbiterState(Enum):
    IDLE = "idle"
    SMOKE_TESTING = "smoke_testing"
    EVALUATING = "evaluating"


@dataclass(frozen=True, slots=True)
class ArbiterContext:
    state: ArbiterState
    active_generation: int
    current_candidate_pr: Optional[int] = None
    current_evaluation_id: str = ""
    current_trigger: str = ""
    handoff_emitted: bool = False
    repo_ref: str = ""
    commit_sha: str = ""
    runtime_image: str = ""
    subscriptions: tuple[str, ...] = ()
    current_candidate: dict[str, Any] = field(default_factory=dict)
    paused: bool = False
    consecutive_failures: int = 0
    last_job_status: str = ""
    last_job_exit_ts: str = ""
    last_ci_result_ts: str = ""


@dataclass(frozen=True, slots=True)
class TransitionRule:
    from_state: ArbiterState
    to_state: ArbiterState


@dataclass(frozen=True, slots=True)
class DomainProtocol:
    transitions: dict[ArbiterState, frozenset[ArbiterState]]
    consumed_events: dict[str, TransitionRule]
    produced_events: dict[tuple[ArbiterState, ArbiterState], tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class Decision:
    next_state: ArbiterContext
    events: tuple[tuple[str, dict[str, Any]], ...] = ()
    side_effects: tuple[Callable[[], None], ...] = ()


SUCCESSION_PROTOCOL = DomainProtocol(
    transitions={
        ArbiterState.IDLE: frozenset({ArbiterState.SMOKE_TESTING}),
        ArbiterState.SMOKE_TESTING: frozenset({ArbiterState.EVALUATING, ArbiterState.IDLE}),
        ArbiterState.EVALUATING: frozenset({ArbiterState.IDLE}),
    },
    consumed_events={
        TAG_CI_RESULT: TransitionRule(ArbiterState.IDLE, ArbiterState.SMOKE_TESTING),
        GENERATION_EVALUATION: TransitionRule(ArbiterState.EVALUATING, ArbiterState.IDLE),
        GENERATION_HANDOFF: TransitionRule(ArbiterState.EVALUATING, ArbiterState.IDLE),
        GENERATION_HANDOFF_OBSERVED: TransitionRule(ArbiterState.EVALUATING, ArbiterState.IDLE),
    },
    produced_events={
        (ArbiterState.IDLE, ArbiterState.SMOKE_TESTING): (EVALUATION_STARTED,),
        (ArbiterState.SMOKE_TESTING, ArbiterState.IDLE): (
            GENERATION_REJECTED,
            EVALUATION_END,
        ),
        (ArbiterState.EVALUATING, ArbiterState.IDLE): (EVALUATION_END,),
        (ArbiterState.EVALUATING, ArbiterState.EVALUATING): (GENERATION_HANDOFF_OBSERVED,),
    },
)


class GiteaClient:
    """Client to interact with Gitea API for PR merging."""

    def __init__(self, base_url: str, token: str):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.client = httpx.Client(
            base_url=self.base_url,
            headers={"Authorization": f"token {self.token}"},
            timeout=10.0,
        )

    def merge_pr(self, owner: str, repo: str, pr_index: int) -> bool:
        url = f"/api/v1/repos/{owner}/{repo}/pulls/{pr_index}/merge"
        try:
            response = self.client.post(
                url,
                json={
                    "Do": "squash",
                    "MergeMessageField": "Auto-merged by Supervisor after successful evaluation.",
                },
            )
            response.raise_for_status()
            return True
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 405:
                logger.warning("PR #%s may already be merged or not mergeable.", pr_index)
                return True
            logger.error("Failed to merge PR #%s: %s", pr_index, exc.response.text)
            return False
        except Exception as exc:  # pragma: no cover - defensive logging wrapper
            logger.error("Failed to call Gitea API: %s", exc)
            return False


def _idle_context(active_generation: int, preserve_from: ArbiterContext | None = None) -> ArbiterContext:
    preserved = preserve_from or ArbiterContext(state=ArbiterState.IDLE, active_generation=active_generation)
    return ArbiterContext(
        state=ArbiterState.IDLE,
        active_generation=active_generation,
        paused=preserved.paused,
        consecutive_failures=preserved.consecutive_failures,
        last_job_status=preserved.last_job_status,
        last_job_exit_ts=preserved.last_job_exit_ts,
        last_ci_result_ts=preserved.last_ci_result_ts,
    )


def _candidate_repo_ref(ctx: ArbiterContext, payload_repo_ref: str = "") -> str:
    return payload_repo_ref or ctx.repo_ref or ctx.current_candidate.get("repo_ref") or ctx.current_candidate.get("branch", "")


def _candidate_commit_sha(ctx: ArbiterContext, payload_commit_sha: str = "") -> str:
    return payload_commit_sha or ctx.commit_sha or ctx.current_candidate.get("commit_sha", "")


def _decision(ctx: ArbiterContext, *events: tuple[str, dict[str, Any]]) -> Decision:
    return Decision(next_state=ctx, events=events)


def reduce_tag_ci_result(ctx: ArbiterContext, payload: CIResultData) -> Decision:
    if ctx.state != ArbiterState.IDLE:
        logger.warning("Ignoring tag_ci_result, arbiter in %s", ctx.state)
        return _decision(ctx)
    if not payload.passed:
        return _decision(ctx)

    repo_ref = payload.repo_ref or payload.branch
    evaluation_id = uuid4().hex
    next_ctx = replace(
        ctx,
        state=ArbiterState.SMOKE_TESTING,
        current_candidate_pr=payload.pr_number,
        current_evaluation_id=evaluation_id,
        current_trigger=TAG_CI_RESULT,
        handoff_emitted=False,
        repo_ref=repo_ref,
        commit_sha=payload.commit_sha,
        runtime_image=payload.runtime_image,
        subscriptions=tuple(payload.subscriptions),
        current_candidate=payload.model_dump(),
    )
    started = EvaluationStartedData(
        evaluation_id=evaluation_id,
        generation=ctx.active_generation,
        trigger=TAG_CI_RESULT,
        pr_number=payload.pr_number,
        repo_ref=repo_ref,
        commit_sha=payload.commit_sha,
    )
    return _decision(next_ctx, (EVALUATION_STARTED, started.model_dump()))


def reduce_smoke_test_result(ctx: ArbiterContext, passed: bool, reason: str = "") -> Decision:
    if ctx.state != ArbiterState.SMOKE_TESTING:
        logger.warning("Ignoring smoke test result, arbiter in %s", ctx.state)
        return _decision(ctx)
    if passed:
        return _decision(replace(ctx, state=ArbiterState.EVALUATING))

    rejection = GenerationRejectedData(
        reason=reason or "Smoke test failed",
        pr_number=ctx.current_candidate_pr,
        repo_ref=_candidate_repo_ref(ctx),
        commit_sha=_candidate_commit_sha(ctx),
    )
    end = EvaluationEndData(
        evaluation_id=ctx.current_evaluation_id,
        generation=ctx.active_generation,
        status="rejected",
        reason=rejection.reason,
        repo_ref=rejection.repo_ref,
        commit_sha=rejection.commit_sha,
        trigger=ctx.current_trigger,
        pr_number=ctx.current_candidate_pr,
    )
    return _decision(
        _idle_context(ctx.active_generation, preserve_from=ctx),
        (GENERATION_REJECTED, rejection.model_dump()),
        (EVALUATION_END, end.model_dump()),
    )


def reduce_generation_evaluation(ctx: ArbiterContext, payload: GenerationEvaluationData) -> Decision:
    if ctx.state != ArbiterState.EVALUATING:
        logger.warning("Ignoring generation_evaluation, arbiter in %s", ctx.state)
        return _decision(ctx)
    if payload.approved:
        return _decision(ctx)

    rejection = GenerationRejectedData(
        reason=payload.reason or "Evaluation failed",
        pr_number=ctx.current_candidate_pr,
        repo_ref=_candidate_repo_ref(ctx, payload.repo_ref),
        commit_sha=_candidate_commit_sha(ctx, payload.commit_sha),
    )
    end = EvaluationEndData(
        evaluation_id=ctx.current_evaluation_id,
        generation=ctx.active_generation,
        status="rejected",
        reason=rejection.reason,
        repo_ref=rejection.repo_ref,
        commit_sha=rejection.commit_sha,
        trigger=ctx.current_trigger,
        pr_number=ctx.current_candidate_pr,
    )
    return _decision(
        _idle_context(ctx.active_generation, preserve_from=ctx),
        (GENERATION_REJECTED, rejection.model_dump()),
        (EVALUATION_END, end.model_dump()),
    )


def reduce_auto_handoff(ctx: ArbiterContext) -> Decision:
    if ctx.state != ArbiterState.EVALUATING or ctx.handoff_emitted:
        return _decision(ctx)

    handoff = GenerationHandoffData(
        from_generation=ctx.active_generation,
        to_generation=ctx.active_generation + 1,
        pr_number=ctx.current_candidate_pr,
        repo_ref=_candidate_repo_ref(ctx),
        commit_sha=_candidate_commit_sha(ctx),
        runtime_image=ctx.runtime_image,
        subscriptions=list(ctx.subscriptions),
    )
    next_ctx = replace(ctx, handoff_emitted=True)
    return _decision(next_ctx, (GENERATION_HANDOFF_OBSERVED, handoff.model_dump()))

def reduce_generation_handoff(ctx: ArbiterContext, payload: GenerationHandoffData) -> Decision:
    if ctx.state != ArbiterState.EVALUATING:
        return _decision(ctx)

    if payload.to_generation <= ctx.active_generation:
        logger.info(
            "Ignoring non-advancing generation handoff to Gen %s (current=%s).",
            payload.to_generation,
            ctx.active_generation,
        )
        return _decision(ctx)

    if payload.to_generation != ctx.active_generation + 1:
        logger.warning(
            "Generation handoff skipped expected next generation: current=%s to=%s.",
            ctx.active_generation,
            payload.to_generation,
        )
    if payload.from_generation != ctx.active_generation:
        logger.warning(
            "Generation handoff source mismatch: current=%s payload.from=%s.",
            ctx.active_generation,
            payload.from_generation,
        )
    expected_repo_ref = _candidate_repo_ref(ctx)
    if expected_repo_ref and payload.repo_ref and payload.repo_ref != expected_repo_ref:
        logger.warning(
            "Generation handoff repo_ref mismatch: expected=%s payload=%s.",
            expected_repo_ref,
            payload.repo_ref,
        )
    expected_commit_sha = _candidate_commit_sha(ctx)
    if expected_commit_sha and payload.commit_sha and payload.commit_sha != expected_commit_sha:
        logger.warning(
            "Generation handoff commit mismatch: expected=%s payload=%s.",
            expected_commit_sha,
            payload.commit_sha,
        )
    if (
        ctx.current_candidate_pr is not None
        and payload.pr_number is not None
        and payload.pr_number != ctx.current_candidate_pr
    ):
        logger.warning(
            "Generation handoff PR mismatch: expected=%s payload=%s.",
            ctx.current_candidate_pr,
            payload.pr_number,
        )

    end = EvaluationEndData(
        evaluation_id=ctx.current_evaluation_id,
        generation=payload.to_generation,
        status="completed",
        reason="handoff_consumed",
        repo_ref=payload.repo_ref,
        commit_sha=payload.commit_sha,
        trigger=ctx.current_trigger,
        pr_number=payload.pr_number,
    )
    return _decision(
        _idle_context(payload.to_generation, preserve_from=ctx),
        (EVALUATION_END, end.model_dump()),
    )


def reduce_generation_handoff_observed(ctx: ArbiterContext, payload: GenerationHandoffData) -> Decision:
    return reduce_generation_handoff(ctx, payload)


def reduce_handoff_consumed(
    ctx: ArbiterContext,
    to_generation: int,
    handoff: Optional[GenerationHandoffData] = None,
) -> Decision:
    payload = handoff or GenerationHandoffData(
        from_generation=max(0, to_generation - 1),
        to_generation=to_generation,
        pr_number=ctx.current_candidate_pr,
        repo_ref=_candidate_repo_ref(ctx),
        commit_sha=_candidate_commit_sha(ctx),
        runtime_image=ctx.runtime_image,
        subscriptions=list(ctx.subscriptions),
    )
    return reduce_generation_handoff(ctx, payload)


def reduce_job_terminal(
    ctx: ArbiterContext,
    *,
    event_type: str,
    event_ts: str,
    trigger_event_type: str,
) -> Decision:
    next_ctx = replace(
        ctx,
        consecutive_failures=ctx.consecutive_failures + 1 if event_type in FAILURE_TERMINAL_EVENTS else 0,
        last_job_status=event_type,
        last_job_exit_ts=event_ts,
    )
    if event_type not in {JOB_SUCCEEDED, JOB_OBSERVED_SUCCEEDED}:
        return _decision(next_ctx)
    if trigger_event_type not in SUCCESSION_TRIGGER_EVENTS:
        return _decision(next_ctx)
    return reduce_auto_handoff(next_ctx)


def reduce_pause(ctx: ArbiterContext) -> Decision:
    return _decision(replace(ctx, paused=True))


def reduce_resume(ctx: ArbiterContext) -> Decision:
    return _decision(replace(ctx, paused=False, consecutive_failures=0))


def reduce_ci_result_timestamp(ctx: ArbiterContext, ts: str) -> Decision:
    return _decision(replace(ctx, last_ci_result_ts=ts))


class Arbiter:
    """Reducer-backed arbiter with a compatibility wrapper API."""

    def __init__(
        self,
        eventstore: EventStoreClient,
        gitea: Optional[GiteaClient] = None,
        gitea_owner: str = "palimpsest",
        gitea_repo: str = "palimpsest-v2",
    ):
        self.eventstore = eventstore
        self.gitea = gitea
        self.gitea_owner = gitea_owner
        self.gitea_repo = gitea_repo
        self._ctx = _idle_context(0)

    @property
    def state(self) -> ArbiterState:
        return self._ctx.state

    @state.setter
    def state(self, value: ArbiterState) -> None:
        self._ctx = replace(self._ctx, state=value)

    @property
    def active_generation(self) -> int:
        return self._ctx.active_generation

    @active_generation.setter
    def active_generation(self, value: int) -> None:
        self._ctx = replace(self._ctx, active_generation=value)

    @property
    def current_candidate_pr(self) -> Optional[int]:
        return self._ctx.current_candidate_pr

    @property
    def current_evaluation_id(self) -> str:
        return self._ctx.current_evaluation_id

    @property
    def handoff_emitted(self) -> bool:
        return self._ctx.handoff_emitted

    @property
    def current_candidate(self) -> dict[str, Any]:
        return dict(self._ctx.current_candidate)

    @property
    def paused(self) -> bool:
        return self._ctx.paused

    @paused.setter
    def paused(self, value: bool) -> None:
        self._ctx = replace(self._ctx, paused=value)

    @property
    def consecutive_failures(self) -> int:
        return self._ctx.consecutive_failures

    @consecutive_failures.setter
    def consecutive_failures(self, value: int) -> None:
        self._ctx = replace(self._ctx, consecutive_failures=value)

    @property
    def last_job_status(self) -> str:
        return self._ctx.last_job_status

    @property
    def last_job_exit_ts(self) -> str:
        return self._ctx.last_job_exit_ts

    @property
    def last_ci_result_ts(self) -> str:
        return self._ctx.last_ci_result_ts

    def _with_generation(self, current_gen: int) -> ArbiterContext:
        return replace(self._ctx, active_generation=current_gen)

    def _apply(self, decision: Decision) -> None:
        self._ctx = decision.next_state
        for event_type, payload in decision.events:
            self.eventstore.append(event_type, payload)
        for side_effect in decision.side_effects:
            side_effect()

    def handle_tag_ci_result(self, event_data: dict[str, Any], current_gen: int) -> None:
        payload = CIResultData.model_validate(event_data)
        self._ctx = self._with_generation(current_gen)
        self._apply(reduce_tag_ci_result(self._ctx, payload))

    def handle_ci_result(self, event_data: dict[str, Any], current_gen: int) -> None:
        logger.info("Ignoring legacy ci_result for succession arbiter path.")

    def handle_smoke_test_result(self, *, passed: bool, current_gen: int, reason: str = "") -> None:
        self._ctx = self._with_generation(current_gen)
        self._apply(reduce_smoke_test_result(self._ctx, passed, reason))

    def handle_generation_evaluation(self, event_data: dict[str, Any], current_gen: int) -> None:
        payload = GenerationEvaluationData.model_validate(event_data)
        self._ctx = self._with_generation(current_gen)
        self._apply(reduce_generation_evaluation(self._ctx, payload))

    def auto_handoff_if_needed(self, current_gen: int) -> bool:
        self._ctx = self._with_generation(current_gen)
        decision = reduce_auto_handoff(self._ctx)
        if not decision.events:
            return False
        self._apply(decision)
        return True

    def handle_generation_handoff(self, event_data: dict[str, Any]) -> None:
        payload = GenerationHandoffData.model_validate(event_data)
        self._apply(reduce_generation_handoff(self._ctx, payload))

    def handle_job_terminal(self, *, event_type: str, event_ts: str, trigger_event_type: str) -> None:
        self._apply(
            reduce_job_terminal(
                self._ctx,
                event_type=event_type,
                event_ts=event_ts,
                trigger_event_type=trigger_event_type,
            )
        )

    def handle_pause(self) -> None:
        self._apply(reduce_pause(self._ctx))

    def handle_resume(self) -> None:
        self._apply(reduce_resume(self._ctx))

    def handle_ci_result_timestamp(self, ts: str) -> None:
        self._apply(reduce_ci_result_timestamp(self._ctx, ts))

    def replay_job_terminal(self, *, event_type: str, event_ts: str, trigger_event_type: str) -> None:
        """Update domain state from a historical terminal event without appending to EventStore."""
        decision = reduce_job_terminal(
            self._ctx,
            event_type=event_type,
            event_ts=event_ts,
            trigger_event_type=trigger_event_type,
        )
        self._ctx = decision.next_state

    def replay_ci_result_timestamp(self, ts: str) -> None:
        """Update CI result timestamp from history without appending to EventStore."""
        decision = reduce_ci_result_timestamp(self._ctx, ts)
        self._ctx = decision.next_state

    def clear_evaluation_if_handoff_consumed(
        self,
        to_generation: int,
        handoff: Optional[GenerationHandoffData] = None,
    ) -> None:
        self._apply(reduce_handoff_consumed(self._ctx, to_generation, handoff))
