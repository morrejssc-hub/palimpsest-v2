import logging
import os
import queue
import signal
import sys
import threading
import time
from contextlib import asynccontextmanager
from uuid import uuid4

import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel

from palimpsest_contracts.client import EventStoreClient
from palimpsest_contracts.models import Event
from palimpsest_contracts.events import (
    COMMIT_CI_RESULT,
    CI_RESULT,
    EVALUATION_END,
    GENERATION_EVALUATION,
    GENERATION_HANDOFF,
    GENERATION_HANDOFF_OBSERVED,
    JOB_FAILED,
    JOB_OBSERVED_FAILED,
    JOB_OBSERVED_SUCCEEDED,
    JOB_SUCCEEDED,
    JOB_TERMINAL_EVENTS,
    OPERATOR_INTERVENTION,
    OPERATOR_INTERVENTION_ENDED,
    OPERATOR_INTERVENTION_STARTED,
    PLAN_ABANDONED,
    PLAN_COMPLETED,
    PLAN_FAILED,
    PR_CREATED,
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
    TURN_DISPATCHED,
)
from palimpsest_contracts.models import (
    CIResultData,
    GenerationHandoffData,
    JobLifecycleData,
    OperatorInterventionEndedData,
    OperatorInterventionStartedData,
    PREventData,
    PlanTerminalData,
    SupervisorCheckpointData,
    SupervisorPausedData,
    SupervisorRecoveryFailedData,
    SupervisorStartedData,
    SupervisorStateRebuiltData,
    TaskAbandonedData,
    TaskCompletedData,
    TaskCreatedData,
    TaskFailedData,
    TurnDispatchedData,
)

from .api import app, app_state
from .arbiter import Arbiter, GiteaClient
from .arbiter import ArbiterState
from .config import load_config
from .dag import TaskGraph, TaskStatus
from .executor import JobStatus, K8sJobExecutor, SubprocessExecutor
from .poller import Poller
from .router import RouteEntry, Router

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

BOOTSTRAP_SUBSCRIPTIONS = [
    "supervisor_started",
    "genesis",
    COMMIT_CI_RESULT,
    TAG_CI_RESULT,
    "generation_handoff",
    GENERATION_HANDOFF_OBSERVED,
    OPERATOR_INTERVENTION,
    "*",
]
MAX_STARTUP_RECOVERY_ATTEMPTS = 3
SUCCESSION_TRIGGER_EVENTS = {TAG_CI_RESULT}
CONTINUATION_TIMER_EVENT_TYPES = {COMMIT_CI_RESULT, CI_RESULT, TAG_CI_RESULT}


def _webhook_event_types(subscriptions: list[str]) -> list[str]:
    required = {
        COMMIT_CI_RESULT,
        CI_RESULT,  # legacy compatibility
        TAG_CI_RESULT,
        GENERATION_EVALUATION,
        GENERATION_HANDOFF,
        GENERATION_HANDOFF_OBSERVED,
        EVALUATION_END,
        OPERATOR_INTERVENTION,
        TASK_CREATED,
        TASK_COMPLETED,
        TASK_FAILED,
        TASK_ABANDONED,
    }
    return sorted(set(subscriptions + list(required)))


def wait_for_eventstore(client: EventStoreClient, timeout_seconds: int = 120, interval_seconds: float = 2.0) -> None:
    deadline = time.time() + timeout_seconds
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            client.get_stats()
            return
        except Exception as exc:
            last_error = exc
            logger.info("Waiting for EventStore to become reachable...")
            time.sleep(interval_seconds)
    raise RuntimeError(f"EventStore did not become reachable within {timeout_seconds}s: {last_error}")


def _current_route(arbiter: Arbiter, router: Router) -> RouteEntry:
    for route in router._routes.values():
        return route
    return RouteEntry(generation=arbiter.active_generation, workspace_ref="", runtime_image="")


def _terminal_turn_ids(events) -> set[str]:
    return {
        event.data.get("turn_id", "")
        for event in events
        if event.type in JOB_TERMINAL_EVENTS and event.data.get("turn_id")
    }


def _dispatched_turns(events) -> dict[str, dict]:
    turns: dict[str, dict] = {}
    for event in events:
        if event.type != TURN_DISPATCHED:
            continue
        payload = TurnDispatchedData.model_validate(event.data)
        turns[payload.turn_id] = payload.model_dump(exclude_none=True)
    return turns


def _events_since_startup(events, startup_id: str) -> list:
    startup_ts = None
    for event in events:
        if event.type == SUPERVISOR_STARTED and event.data.get("startup_id") == startup_id:
            startup_ts = event.ts
            break
    if not startup_ts:
        return []
    return [event for event in events if event.ts >= startup_ts]


def rebuild_runtime_state(
    client: EventStoreClient,
    router: Router,
    arbiter: Arbiter,
    task_graph: TaskGraph | None = None,
) -> tuple[dict[str, dict], list, RouteEntry, dict]:
    # Query the latest handoff directly by type so generation recovery is not
    # dependent on a possibly stale generic event window.
    handoff_events = client.query(type=GENERATION_HANDOFF, limit=1, order="desc")
    handoff_observed_events = client.query(type=GENERATION_HANDOFF_OBSERVED, limit=1, order="desc")
    latest_handoff = None
    for candidates in (handoff_events, handoff_observed_events):
        if candidates:
            parsed = GenerationHandoffData.model_validate(candidates[0].data)
            if latest_handoff is None or parsed.to_generation > latest_handoff.to_generation:
                latest_handoff = parsed

    # Keep a recent chronological window for active jobs and terminal status.
    events_desc = client.query(limit=1000, order="desc")
    events = list(reversed(events_desc))

    for event in events:
        if event.type in JOB_TERMINAL_EVENTS:
            arbiter.replay_job_terminal(
                event_type=event.type,
                event_ts=event.ts,
                trigger_event_type=event.data.get("trigger_event_type", "") if isinstance(event.data, dict) else "",
            )
        if event.type in CONTINUATION_TIMER_EVENT_TYPES:
            arbiter.replay_ci_result_timestamp(event.ts)
        if task_graph is not None:
            if event.type == TASK_CREATED:
                task_graph.upsert_task(TaskCreatedData.model_validate(event.data))
            elif event.type == TASK_COMPLETED:
                payload = TaskCompletedData.model_validate(event.data)
                task_graph.mark_completed(payload.task_id)
            elif event.type == TASK_FAILED:
                payload = TaskFailedData.model_validate(event.data)
                task_graph.mark_failed_terminal(payload.task_id, reason=payload.reason)
            elif event.type == TASK_ABANDONED:
                payload = TaskAbandonedData.model_validate(event.data)
                task_graph.mark_abandoned(payload.task_id, reason=payload.reason)

    if latest_handoff:
        arbiter.active_generation = latest_handoff.to_generation
        router.update_subscriptions(
            generation=latest_handoff.to_generation,
            event_types=latest_handoff.subscriptions or BOOTSTRAP_SUBSCRIPTIONS,
            workspace_ref=latest_handoff.repo_ref or latest_handoff.commit_sha,
            runtime_image=latest_handoff.runtime_image,
        )
    else:
        arbiter.active_generation = 0
        router.update_subscriptions(generation=0, event_types=BOOTSTRAP_SUBSCRIPTIONS)

    dispatched = _dispatched_turns(events)
    terminal_turn_ids = _terminal_turn_ids(events)
    active_jobs: dict[str, dict] = {}
    for turn_id, payload in dispatched.items():
        if turn_id in terminal_turn_ids:
            continue
        active_jobs[payload["job_id"]] = {
            "job_id": payload["job_id"],
            "turn_id": turn_id,
            "generation": payload["generation"],
            "trigger_event_id": payload["trigger_event_id"],
            "agent_id": payload["agent_id"],
            "startup_id": payload.get("startup_id", ""),
            "attempt": payload.get("attempt", 1),
            "trigger_event_type": payload.get("trigger_event_type", ""),
        }
        if payload.get("task_id"):
            active_jobs[payload["job_id"]]["task_id"] = payload["task_id"]
        if payload.get("plan_id"):
            active_jobs[payload["job_id"]]["plan_id"] = payload["plan_id"]
        if payload.get("git_coordinates"):
            active_jobs[payload["job_id"]]["git_coordinates"] = payload["git_coordinates"]
            if task_graph is not None and payload.get("task_id"):
                task_graph.mark_running(payload["task_id"], job_id=payload["job_id"])

    active_generations = {job["generation"] for job in active_jobs.values()}
    if active_generations:
        router.mark_job_running(max(active_generations))

    runtime_state = {
        "last_checkpoint_at": time.time(),
        "startup_dispatched": False,
    }
    return active_jobs, events, _current_route(arbiter, router), runtime_state


def emit_state_rebuilt(client: EventStoreClient, startup_id: str, arbiter: Arbiter, router: Router, active_jobs: dict[str, dict]):
    payload = SupervisorStateRebuiltData(
        startup_id=startup_id,
        active_generation=arbiter.active_generation,
        subscriptions=list(router._routes.keys()),
        pending_turn_ids=[job["turn_id"] for job in active_jobs.values()],
    )
    return client.append(SUPERVISOR_STATE_REBUILT, payload.model_dump())


def emit_checkpoint(client: EventStoreClient, startup_id: str, arbiter: Arbiter, active_jobs: dict[str, dict], runtime_state: dict, action: str = "none"):
    idle_seconds = 0
    timer_anchor_ts = arbiter.last_ci_result_ts or arbiter.last_job_exit_ts
    if timer_anchor_ts:
        try:
            from datetime import datetime, timezone
            ts = datetime.fromisoformat(timer_anchor_ts.replace("Z", "+00:00"))
            idle_seconds = max(0, int((datetime.now(timezone.utc) - ts).total_seconds()))
        except Exception:
            idle_seconds = 0
    payload = SupervisorCheckpointData(
        startup_id=startup_id,
        active_generation=arbiter.active_generation,
        active_job_ids=list(active_jobs.keys()),
        consecutive_failures=arbiter.consecutive_failures,
        last_job_status=arbiter.last_job_status,
        last_job_exit_ts=arbiter.last_job_exit_ts,
        idle_seconds=idle_seconds,
        action=action,
    )
    return client.append(SUPERVISOR_CHECKPOINT, payload.model_dump())


def dispatch_turn(
    client: EventStoreClient,
    executor,
    config,
    router: Router,
    active_jobs: dict[str, dict],
    event,
    route_entry: RouteEntry,
    startup_id: str = "",
    attempt: int = 1,
    git_coordinates: dict[str, str] | None = None,
    task_id: str | None = None,
    plan_id: str | None = None,
):
    turn_id = uuid4().hex
    job_id = f"job-agent-gen{route_entry.generation}-{uuid4().hex[:8]}"
    agent_id = f"agent-gen{route_entry.generation}"
    payload = TurnDispatchedData(
        turn_id=turn_id,
        job_id=job_id,
        generation=route_entry.generation,
        trigger_event_id=str(event.id),
        trigger_event_type=event.type,
        agent_id=agent_id,
        workspace_ref=route_entry.workspace_ref,
        runtime_image=route_entry.runtime_image,
        startup_id=startup_id,
        attempt=attempt,
        task_id=task_id,
        plan_id=plan_id,
        git_coordinates=git_coordinates,
    )
    payload_dict = payload.model_dump(exclude_none=True)
    client.append(TURN_DISPATCHED, payload_dict)
    try:
        executor.launch(
            agent_id=agent_id,
            generation=route_entry.generation,
            trigger_event_id=str(event.id),
            env=config.get_agent_env(),
            workspace_ref=route_entry.workspace_ref,
            runtime_image=route_entry.runtime_image,
            turn_id=turn_id,
            job_id=job_id,
            git_coordinates=git_coordinates,
        )
    except Exception as exc:
        client.append(
            JOB_OBSERVED_FAILED,
            JobLifecycleData(
                turn_id=turn_id,
                job_id=job_id,
                generation=route_entry.generation,
                trigger_event_id=str(event.id),
                agent_id=agent_id,
                detail=f"dispatch failed: {exc}",
                startup_id=startup_id,
                attempt=attempt,
            ).model_dump(),
        )
        router.mark_job_done(route_entry.generation)
        raise

    active_jobs[job_id] = {
        "job_id": job_id,
        "turn_id": turn_id,
        "generation": route_entry.generation,
        "trigger_event_id": str(event.id),
        "agent_id": agent_id,
        "startup_id": startup_id,
        "attempt": attempt,
        "trigger_event_type": event.type,
    }
    if task_id:
        active_jobs[job_id]["task_id"] = task_id
    if plan_id:
        active_jobs[job_id]["plan_id"] = plan_id
    if git_coordinates:
        active_jobs[job_id]["git_coordinates"] = git_coordinates
    router.mark_job_running(route_entry.generation)
    return job_id


def dispatch_turn_with_intervention_tracking(
    client: EventStoreClient,
    executor,
    config,
    router: Router,
    active_jobs: dict[str, dict],
    event,
    route_entry: RouteEntry,
    startup_id: str = "",
    attempt: int = 1,
) -> str:
    job_id = dispatch_turn(
        client,
        executor,
        config,
        router,
        active_jobs,
        event,
        route_entry,
        startup_id=startup_id,
        attempt=attempt,
    )
    if event.type == OPERATOR_INTERVENTION:
        job_state = active_jobs.get(job_id, {})
        trigger_data = event.data if isinstance(event.data, dict) else {}
        _emit_operator_intervention_started(client, event, job_state, trigger_data)
    return job_id


def _record_observed_terminal(client: EventStoreClient, event_type: str, job_id: str, job_state: dict, detail: str = ""):
    client.append(
        event_type,
        JobLifecycleData(
            turn_id=job_state["turn_id"],
            job_id=job_id,
            generation=job_state["generation"],
            trigger_event_id=job_state["trigger_event_id"],
            agent_id=job_state["agent_id"],
            detail=detail,
            startup_id=job_state.get("startup_id", ""),
            attempt=job_state.get("attempt", 1),
        ).model_dump(),
    )


def _emit_operator_intervention_started(
    client: EventStoreClient,
    trigger_event,
    job_state: dict,
    trigger_data: dict | None,
) -> None:
    payload = OperatorInterventionStartedData(
        intervention_event_id=str(trigger_event.id),
        generation=job_state["generation"],
        turn_id=job_state["turn_id"],
        job_id=job_state.get("job_id", "") or "",
        requested_by=str((trigger_data or {}).get("requested_by", "operator")),
        purpose=str((trigger_data or {}).get("purpose", "manual_intervention")),
    )
    client.append(OPERATOR_INTERVENTION_STARTED, payload.model_dump())


def _emit_operator_intervention_ended(
    client: EventStoreClient,
    *,
    trigger_event_id: str,
    job_id: str,
    job_state: dict,
    terminal_event,
) -> None:
    status = "succeeded" if terminal_event.type in {JOB_SUCCEEDED, JOB_OBSERVED_SUCCEEDED} else "failed"
    terminal_data = terminal_event.data if isinstance(terminal_event.data, dict) else {}
    payload = OperatorInterventionEndedData(
        intervention_event_id=trigger_event_id,
        generation=job_state["generation"],
        turn_id=job_state["turn_id"],
        job_id=job_id,
        status=status,
        terminal_event_type=terminal_event.type,
        terminal_event_id=str(terminal_event.id),
        detail=str(terminal_data.get("detail", "")),
        final_output=str(terminal_data.get("final_output", "")),
    )
    client.append(OPERATOR_INTERVENTION_ENDED, payload.model_dump())


def _handle_job_lifecycle_event(event, active_jobs: dict[str, dict], router: Router) -> dict | None:
    turn_id = event.data.get("turn_id")
    if not turn_id:
        return None
    for job_id, job_state in list(active_jobs.items()):
        if job_state["turn_id"] != turn_id:
            continue
        router.mark_job_done(job_state["generation"])
        del active_jobs[job_id]
        return job_state
    return None


def _task_git_coordinates(task: TaskCreatedData) -> dict[str, str]:
    payload = {
        "repo_url": task.git_target.repo_url,
        "source_ref": task.git_target.source_ref,
    }
    if task.git_target.target_ref:
        payload["target_ref"] = task.git_target.target_ref
    return payload


def _dispatch_ready_task_if_any(
    client: EventStoreClient,
    executor,
    config,
    router: Router,
    arbiter: Arbiter,
    active_jobs: dict[str, dict],
    startup_id: str,
    task_graph: TaskGraph,
    *,
    external_active_jobs: list[str] | None = None,
) -> bool:
    if active_jobs or arbiter.paused or external_active_jobs:
        return False
    ready = task_graph.ready_tasks()
    if not ready:
        return False
    task = ready[0]
    trigger_event = Event(
        id=f"task-trigger-{task.task_id}-{uuid4().hex[:8]}",
        source_id="supervisor",
        type=TASK_CREATED,
        ts=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        data={"task_id": task.task_id, "plan_id": task.plan_id},
    )
    route_entry = _current_route(arbiter, router)
    git_coordinates = _task_git_coordinates(task)
    job_id = dispatch_turn(
        client,
        executor,
        config,
        router,
        active_jobs,
        trigger_event,
        route_entry,
        startup_id=startup_id,
        attempt=1,
        git_coordinates=git_coordinates,
        task_id=task.task_id,
        plan_id=task.plan_id,
    )
    task_graph.mark_running(task.task_id, job_id=job_id)
    return True


def _handle_task_job_terminal(
    client: EventStoreClient,
    task_graph: TaskGraph,
    job_state: dict,
    terminal_event,
) -> None:
    task_id = str(job_state.get("task_id", "")).strip()
    if not task_id:
        return

    plan_id = str(job_state.get("plan_id", "")).strip()
    terminal_data = terminal_event.data if isinstance(terminal_event.data, dict) else {}

    if terminal_event.type in {JOB_SUCCEEDED, JOB_OBSERVED_SUCCEEDED}:
        task_graph.mark_completed(task_id)
        git_result_payload = terminal_data.get("git_result")
        payload = TaskCompletedData(
            task_id=task_id,
            plan_id=plan_id,
            git_result=git_result_payload if isinstance(git_result_payload, dict) else None,
        )
        client.append(TASK_COMPLETED, payload.model_dump(exclude_none=True))

        node = task_graph.get(task_id)
        if node and node.task.git_target.target_ref:
            source_branch = node.task.git_target.target_ref
            target_branch = node.task.git_target.source_ref or "main"
            client.append(
                PR_CREATED,
                PREventData(
                    plan_id=plan_id,
                    task_id=task_id,
                    repo=node.task.git_target.repo_url,
                    source_branch=source_branch,
                    target_branch=target_branch,
                ).model_dump(exclude_none=True),
            )

        if plan_id and task_graph.plan_completed(plan_id):
            client.append(PLAN_COMPLETED, PlanTerminalData(plan_id=plan_id).model_dump())
        return

    detail = str(terminal_data.get("detail", ""))
    should_retry = task_graph.mark_failed(task_id, reason=detail)
    if should_retry:
        return
    client.append(TASK_FAILED, TaskFailedData(task_id=task_id, plan_id=plan_id, reason=detail).model_dump())
    if plan_id and task_graph.plan_failed(plan_id):
        client.append(PLAN_FAILED, PlanTerminalData(plan_id=plan_id, reason=detail).model_dump())


def _handle_task_abandoned(
    client: EventStoreClient,
    task_graph: TaskGraph,
    event,
) -> None:
    """Handle a task_abandoned event from the plan agent (dynamic DAG adjustment).

    Marks the task as abandoned in the DAG. The plan agent event is already the
    source-of-truth record in EventStore; supervisor should not re-emit it.
    The plan is NOT treated as failed as a result of abandonment.
    """
    data = event.data if isinstance(event.data, dict) else {}
    task_id = str(data.get("task_id", "")).strip()
    reason = str(data.get("reason", "")).strip()
    if not task_id:
        return
    task_graph.mark_abandoned(task_id, reason=reason)


def _is_current_startup_job(job_state: dict, startup_id: str) -> bool:
    return job_state.get("startup_id", "") == startup_id


def _process_control_commands(
    control_queue: "queue.Queue[dict]",
    client: EventStoreClient,
    executor,
    config,
    router: Router,
    arbiter: Arbiter,
    active_jobs: dict[str, dict],
    runtime_state: dict,
    startup_event,
    startup_id: str,
):
    while True:
        try:
            command = control_queue.get_nowait()
        except queue.Empty:
            return

        action = str(command.get("action", "")).strip()
        reason = str(command.get("reason", "")).strip()
        reason = reason or "operator_requested"

        if action == "pause":
            arbiter.handle_pause()
            client.append(
                SUPERVISOR_PAUSED,
                SupervisorPausedData(
                    startup_id=startup_id,
                    active_generation=arbiter.active_generation,
                    consecutive_failures=arbiter.consecutive_failures,
                    reason=f"manual: {reason}",
                ).model_dump(),
            )
            logger.warning(f"Manual pause requested: {reason}")
            continue

        if action == "resume":
            arbiter.handle_resume()
            emit_checkpoint(client, startup_id, arbiter, active_jobs, runtime_state, action="manual_resume")
            logger.warning(f"Manual resume requested: {reason}")
            continue

        if action == "dispatch":
            if arbiter.paused:
                emit_checkpoint(
                    client,
                    startup_id,
                    arbiter,
                    active_jobs,
                    runtime_state,
                    action="manual_dispatch_blocked_paused",
                )
                logger.warning("Manual dispatch blocked because runtime is paused.")
                continue
            if active_jobs:
                emit_checkpoint(
                    client,
                    startup_id,
                    arbiter,
                    active_jobs,
                    runtime_state,
                    action="manual_dispatch_blocked_active_job",
                )
                logger.warning("Manual dispatch blocked because active jobs exist.")
                continue
            checkpoint_event = emit_checkpoint(
                client,
                startup_id,
                arbiter,
                active_jobs,
                runtime_state,
                action="manual_dispatch",
            )
            dispatch_turn(
                client,
                executor,
                config,
                router,
                active_jobs,
                checkpoint_event,
                _current_route(arbiter, router),
                startup_id=startup_id,
                attempt=1,
            )
            runtime_state["startup_dispatched"] = True
            logger.warning(f"Manual dispatch accepted: {reason}")
            continue

        logger.warning(f"Ignoring unknown control action: {action}")


def _discover_external_active_jobs(executor, active_jobs: dict[str, dict]) -> list[str]:
    discover = getattr(executor, "discover_active_jobs", None)
    if not callable(discover):
        return []
    try:
        discovered = list(discover())
    except Exception as exc:
        logger.warning(f"Failed to discover external active jobs: {exc}")
        return []
    known = set(active_jobs.keys())
    return [job_id for job_id in discovered if job_id not in known]


def _should_bootstrap(
    current_window_events: list,
    active_jobs: dict[str, dict],
    paused: bool,
    external_active_jobs: list[str] | None = None,
) -> bool:
    if paused or active_jobs:
        return False
    if external_active_jobs:
        return False
    has_dispatch = any(event.type == TURN_DISPATCHED for event in current_window_events)
    return not has_dispatch


def _has_dispatch(current_window_events: list) -> bool:
    return any(event.type == TURN_DISPATCHED for event in current_window_events)


def _parse_event_ts(value: str):
    if not value:
        return None
    try:
        from datetime import datetime

        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None


def _prepare_succession_trigger(event, arbiter: Arbiter) -> bool:
    """Advance the generation state machine for a tag trigger.

    Current lightweight implementation keeps the explicit SMOKE_TESTING state but
    auto-passes it immediately so the existing evaluation turn can run on Gen N.
    Returns whether the event should still be routed to an agent turn.
    """
    payload = CIResultData.model_validate(event.data)
    arbiter.handle_tag_ci_result(payload.model_dump(), arbiter.active_generation)
    if not payload.passed:
        return False
    if arbiter.state == ArbiterState.SMOKE_TESTING:
        arbiter.handle_smoke_test_result(passed=True, current_gen=arbiter.active_generation)
    return True


def _should_dispatch_continuation(
    runtime_state: dict,
    active_jobs: dict[str, dict],
    paused: bool,
    idle_threshold_seconds: float,
    external_active_jobs: list[str] | None = None,
) -> bool:
    if paused or active_jobs:
        return False
    if external_active_jobs:
        return False

    # Prefer a newer CI result as the continuation timer anchor even if the last
    # observed job in this process failed. This prevents stale failures from a
    # previous window from permanently blocking forward progress.
    from datetime import datetime, timezone

    ci_ts = _parse_event_ts(runtime_state.get("last_ci_result_ts", ""))
    last_job_ts = _parse_event_ts(runtime_state.get("last_job_exit_ts", ""))
    last_job_status = runtime_state.get("last_job_status")

    timer_anchor = None
    if ci_ts and (not last_job_ts or ci_ts >= last_job_ts):
        timer_anchor = ci_ts
    elif last_job_status in {"job_succeeded", JOB_OBSERVED_SUCCEEDED} and last_job_ts:
        timer_anchor = last_job_ts

    if timer_anchor is None:
        return False

    idle_seconds = (datetime.now(timezone.utc) - timer_anchor).total_seconds()
    return idle_seconds >= idle_threshold_seconds


def _maybe_retry_startup_dispatch(client, executor, config, router, arbiter, active_jobs, job_state, route_entry, startup_event, startup_id, detail, failure_pause_threshold):
    if job_state.get("trigger_event_type") != SUPERVISOR_STARTED or arbiter.paused:
        return
    attempt = job_state.get("attempt", 1)
    if arbiter.consecutive_failures >= failure_pause_threshold:
        arbiter.handle_pause()
        client.append(
            SUPERVISOR_PAUSED,
            SupervisorPausedData(
                startup_id=startup_id,
                active_generation=job_state["generation"],
                consecutive_failures=arbiter.consecutive_failures,
                reason=detail,
            ).model_dump(),
        )
        return
    if attempt >= MAX_STARTUP_RECOVERY_ATTEMPTS:
        client.append(
            SUPERVISOR_RECOVERY_FAILED,
            SupervisorRecoveryFailedData(
                startup_id=startup_id,
                active_generation=job_state["generation"],
                failed_attempts=attempt,
                reason=detail,
            ).model_dump(),
        )
        return
    logger.warning(f"Retrying startup dispatch for {startup_id}, attempt {attempt + 1}")
    dispatch_turn(client, executor, config, router, active_jobs, startup_event, route_entry, startup_id=startup_id, attempt=attempt + 1)


def _supervisor_loop(
    stop_event: threading.Event,
    config,
    client,
    poller,
    router,
    executor,
    arbiter,
    active_jobs,
    webhook_id,
    startup_event,
    startup_id,
    runtime_state,
    control_queue,
    task_graph: TaskGraph,
):
    logger.info("Starting Supervisor background loop...")
    while not stop_event.is_set():
        try:
            events = poller.poll()
            webhook_url = config.resolved_webhook_url(in_k8s=bool(os.environ.get("KUBERNETES_SERVICE_HOST")))
            for event in events:
                if event.type in JOB_TERMINAL_EVENTS:
                    matched_job = _handle_job_lifecycle_event(event, active_jobs, router)
                    if not matched_job:
                        # Ignore stale terminal events outside the active turn set
                        # so they do not pollute this startup window's failure counter.
                        logger.info(
                            f"Ignoring terminal event {event.type} ({event.id}) with no matching active turn."
                        )
                        continue
                    _handle_task_job_terminal(client, task_graph, matched_job, event)
                    if matched_job.get("trigger_event_type") == OPERATOR_INTERVENTION:
                        _emit_operator_intervention_ended(
                            client,
                            trigger_event_id=matched_job.get("trigger_event_id", ""),
                            job_id=matched_job.get("job_id", ""),
                            job_state=matched_job,
                            terminal_event=event,
                        )
                    if not _is_current_startup_job(matched_job, startup_id):
                        logger.info(
                            f"Ignoring terminal event {event.type} ({event.id}) from stale startup "
                            f"{matched_job.get('startup_id', '')} (current={startup_id})."
                        )
                        continue
                    arbiter.handle_job_terminal(
                        event_type=event.type,
                        event_ts=event.ts,
                        trigger_event_type=matched_job.get("trigger_event_type", ""),
                    )
                    continue

                if event.type == TASK_CREATED:
                    task_graph.upsert_task(TaskCreatedData.model_validate(event.data))
                    continue
                if event.type == TASK_COMPLETED:
                    payload = TaskCompletedData.model_validate(event.data)
                    task_graph.mark_completed(payload.task_id)
                    continue
                if event.type == TASK_FAILED:
                    payload = TaskFailedData.model_validate(event.data)
                    task_graph.mark_failed_terminal(payload.task_id, reason=payload.reason)
                    continue
                if event.type == TASK_ABANDONED:
                    _handle_task_abandoned(client, task_graph, event)
                    continue

                if event.type in CONTINUATION_TIMER_EVENT_TYPES:
                    arbiter.handle_ci_result_timestamp(event.ts)

                should_route = True
                if event.type == TAG_CI_RESULT:
                    should_route = _prepare_succession_trigger(event, arbiter)
                elif event.type == GENERATION_EVALUATION:
                    arbiter.handle_generation_evaluation(event.data, arbiter.active_generation)
                elif event.type in {GENERATION_HANDOFF, GENERATION_HANDOFF_OBSERVED}:
                    handoff = GenerationHandoffData.model_validate(event.data)
                    new_gen = handoff.to_generation
                    if new_gen <= arbiter.active_generation:
                        logger.info(
                            f"Ignoring non-advancing handoff to Gen {new_gen} "
                            f"(current={arbiter.active_generation})."
                        )
                        continue
                    logger.info(f"Handoff complete. Supervisor advancing to Gen {new_gen}")
                    arbiter.clear_evaluation_if_handoff_consumed(new_gen)
                    arbiter.active_generation = new_gen
                    subs = handoff.subscriptions or BOOTSTRAP_SUBSCRIPTIONS
                    router.update_subscriptions(
                        generation=new_gen,
                        event_types=subs,
                        workspace_ref=handoff.repo_ref or handoff.commit_sha,
                        runtime_image=handoff.runtime_image,
                    )
                    if webhook_id:
                        client.delete_webhook(webhook_id)
                        webhook_id = client.register_webhook(
                            url=webhook_url,
                            event_types=_webhook_event_types(subs),
                        )
                if should_route:
                    router.route(event)

            _process_control_commands(
                control_queue,
                client,
                executor,
                config,
                router,
                arbiter,
                active_jobs,
                runtime_state,
                startup_event,
                startup_id,
            )

            if not arbiter.paused:
                while True:
                    dispatch = router.next_dispatch()
                    if not dispatch:
                        break
                    event, route_entry = dispatch
                    logger.info(f"Dispatching event {event.id} ({event.type}) to Gen {route_entry.generation}")
                    dispatch_turn_with_intervention_tracking(
                        client,
                        executor,
                        config,
                        router,
                        active_jobs,
                        event,
                        route_entry,
                        startup_id=startup_id,
                    )
                    runtime_state["startup_dispatched"] = True

            finished_jobs = []
            route_entry = _current_route(arbiter, router)
            for job_id, job_state in list(active_jobs.items()):
                status = executor.status(job_id)
                if status == JobStatus.SUCCEEDED:
                    _record_observed_terminal(client, JOB_OBSERVED_SUCCEEDED, job_id, job_state)
                    executor.cleanup(job_id)
                    router.mark_job_done(job_state["generation"])
                    finished_jobs.append(job_id)
                    if _is_current_startup_job(job_state, startup_id):
                        arbiter.handle_job_terminal(
                            event_type=JOB_OBSERVED_SUCCEEDED,
                            event_ts=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                            trigger_event_type=job_state.get("trigger_event_type", ""),
                        )
                elif status in (JobStatus.FAILED, JobStatus.UNKNOWN):
                    detail = executor.diagnose(job_id)
                    _record_observed_terminal(client, JOB_OBSERVED_FAILED, job_id, job_state, detail=detail or f"executor status={status.value}")
                    router.mark_job_done(job_state["generation"])
                    finished_jobs.append(job_id)
                    if _is_current_startup_job(job_state, startup_id):
                        arbiter.handle_job_terminal(
                            event_type=JOB_OBSERVED_FAILED,
                            event_ts=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                            trigger_event_type=job_state.get("trigger_event_type", ""),
                        )
                        _maybe_retry_startup_dispatch(
                            client,
                            executor,
                            config,
                            router,
                            arbiter,
                            active_jobs,
                            job_state,
                            route_entry,
                            startup_event,
                            startup_id,
                            detail,
                            config.failure_pause_threshold,
                        )
                    else:
                        logger.info(
                            f"Observed stale failed job {job_id} from startup {job_state.get('startup_id', '')}; "
                            "excluding from current failure window."
                        )

            for job_id in finished_jobs:
                del active_jobs[job_id]

            external_active_jobs = _discover_external_active_jobs(executor, active_jobs)
            if external_active_jobs:
                logger.info(
                    f"Detected external active jobs not in local state: {external_active_jobs}. "
                    "Suppressing bootstrap/continuation dispatch."
                )

            if _dispatch_ready_task_if_any(
                client,
                executor,
                config,
                router,
                arbiter,
                active_jobs,
                startup_id,
                task_graph,
                external_active_jobs=external_active_jobs,
            ):
                runtime_state["startup_dispatched"] = True

            # Startup recovery: if rebuild left only stale pending jobs and none are
            # running now, proactively issue one startup dispatch in the new window.
            if (
                not runtime_state.get("startup_dispatched", False)
                and not arbiter.paused
                and not active_jobs
                and not external_active_jobs
            ):
                logger.info("No active jobs after startup reconciliation; dispatching startup event once.")
                dispatch_turn(
                    client,
                    executor,
                    config,
                    router,
                    active_jobs,
                    startup_event,
                    _current_route(arbiter, router),
                    startup_id=startup_id,
                    attempt=1,
                )
                runtime_state["startup_dispatched"] = True

            if time.time() - runtime_state.get("last_checkpoint_at", 0) >= config.checkpoint_interval:
                checkpoint_action = "none"
                if _should_dispatch_continuation(
                    {
                        "last_ci_result_ts": arbiter.last_ci_result_ts,
                        "last_job_exit_ts": arbiter.last_job_exit_ts,
                        "last_job_status": arbiter.last_job_status,
                    },
                    active_jobs,
                    arbiter.paused,
                    config.continuation_idle_seconds,
                    external_active_jobs=external_active_jobs,
                ):
                    checkpoint_action = "continue_dispatch"
                checkpoint_event = emit_checkpoint(client, startup_id, arbiter, active_jobs, runtime_state, action=checkpoint_action)
                runtime_state["last_checkpoint_at"] = time.time()
                if checkpoint_action == "continue_dispatch":
                    logger.info("Checkpoint triggered continuation dispatch.")
                    dispatch_turn(
                        client,
                        executor,
                        config,
                        router,
                        active_jobs,
                        checkpoint_event,
                        _current_route(arbiter, router),
                        startup_id=startup_id,
                        attempt=1,
                    )

            stop_event.wait(config.poll_interval)
        except Exception as e:
            logger.error(f"Error in main loop: {e}", exc_info=True)
            stop_event.wait(5)


@asynccontextmanager
async def lifespan(app: FastAPI):
    config = load_config()
    client = EventStoreClient(base_url=config.eventstore_url, agent_id="supervisor")
    operator_client = EventStoreClient(base_url=config.eventstore_url, agent_id="operator")
    poller = Poller(client)
    router = Router()
    in_k8s = bool(os.environ.get("KUBERNETES_SERVICE_HOST"))
    webhook_url = config.resolved_webhook_url(in_k8s=in_k8s)

    if in_k8s:
        logger.info("Detected Kubernetes environment, using K8sJobExecutor.")
        executor = K8sJobExecutor(namespace="palimpsest")
    else:
        logger.info("Using local SubprocessExecutor.")
        executor = SubprocessExecutor(agent_command=config.agent_command)

    gitea_client = None
    gitea_token = os.environ.get("GITEA_TOKEN", "")
    if gitea_token:
        gitea_client = GiteaClient(base_url=config.gitea_base_url, token=gitea_token)

    arbiter = Arbiter(
        eventstore=client,
        gitea=gitea_client,
        gitea_owner=config.gitea_owner,
        gitea_repo=config.gitea_repo,
    )
    task_graph = TaskGraph()
    active_jobs: dict[str, dict] = {}
    runtime_state = {
        "last_checkpoint_at": time.time(),
        "startup_dispatched": False,
    }
    control_queue: "queue.Queue[dict]" = queue.Queue()

    app_state["router"] = router
    app_state["executor"] = executor
    app_state["arbiter"] = arbiter
    app_state["task_graph"] = task_graph
    app_state["active_jobs"] = active_jobs
    app_state["runtime_state"] = runtime_state
    app_state["control_queue"] = control_queue
    app_state["operator_client"] = operator_client

    stop_event = threading.Event()
    worker_thread = None
    webhook_id = None

    try:
        wait_for_eventstore(client)
        client.register_source(kind="supervisor")
        operator_client.register_source(kind="operator", metadata={"producer": "supervisor_api"})

        startup_id = uuid4().hex
        startup_event = client.append(SUPERVISOR_STARTED, SupervisorStartedData(startup_id=startup_id).model_dump())

        rebuilt_jobs, history, route_entry, rebuilt_state = rebuild_runtime_state(
            client,
            router,
            arbiter,
            task_graph=task_graph,
        )
        active_jobs.update(rebuilt_jobs)
        runtime_state.update(rebuilt_state)
        # Start a fresh failure window for this startup.
        arbiter.consecutive_failures = 0
        rebuilt_event = emit_state_rebuilt(client, startup_id, arbiter, router, active_jobs)
        current_window_events = _events_since_startup(history + [startup_event, rebuilt_event], startup_id)
        runtime_state["startup_dispatched"] = _has_dispatch(current_window_events)
        poller._last_seen_ts = rebuilt_event.ts
        poller._cursor = f"{rebuilt_event.ts}|{rebuilt_event.id}"
        external_active_jobs = _discover_external_active_jobs(executor, active_jobs)

        subs = list(router._routes.keys())
        try:
            webhook_id = client.register_webhook(
                url=webhook_url,
                event_types=_webhook_event_types(subs),
            )
            logger.info(f"Registered webhook: {webhook_id}")
        except Exception as e:
            logger.warning(f"Failed to register webhook: {e}")

        emit_checkpoint(client, startup_id, arbiter, active_jobs, runtime_state, action="startup")
        runtime_state["last_checkpoint_at"] = time.time()

        if _should_bootstrap(
            current_window_events,
            active_jobs,
            arbiter.paused,
            external_active_jobs=external_active_jobs,
        ):
            logger.info("Startup window has no dispatch yet; dispatching startup event.")
            dispatch_turn(client, executor, config, router, active_jobs, startup_event, route_entry, startup_id=startup_id, attempt=1)
            runtime_state["startup_dispatched"] = True

        worker_thread = threading.Thread(
            target=_supervisor_loop,
            args=(
                stop_event,
                config,
                client,
                poller,
                router,
                executor,
                arbiter,
                active_jobs,
                webhook_id,
                startup_event,
                startup_id,
                runtime_state,
                control_queue,
                task_graph,
            ),
            daemon=True,
        )
        worker_thread.start()
        yield
    finally:
        logger.info("Shutting down Supervisor...")
        stop_event.set()
        if worker_thread:
            worker_thread.join(timeout=5)
        if webhook_id:
            try:
                client.delete_webhook(webhook_id)
                logger.info("Deregistered webhook.")
            except Exception:
                pass
        operator_client.close()
        client.close()


app.router.lifespan_context = lifespan


def handle_sigterm(*args):
    logger.info("Received termination signal, initiating shutdown.")
    sys.exit(0)


signal.signal(signal.SIGTERM, handle_sigterm)


def main():
    config = load_config()
    uvicorn.run(app, host="0.0.0.0", port=config.api_port)


if __name__ == "__main__":
    main()
