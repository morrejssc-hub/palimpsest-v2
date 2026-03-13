from fastapi import FastAPI, Request
from fastapi import HTTPException
from pydantic import BaseModel, Field
import logging
import time

try:
    from palimpsest_contracts.events import OPERATOR_INTERVENTION, OPERATOR_INTERVENTION_ENDED
except ImportError:
    OPERATOR_INTERVENTION = "operator_intervention"
    OPERATOR_INTERVENTION_ENDED = "operator_intervention_ended"
from palimpsest_contracts.models import Event
try:
    from palimpsest_contracts.models import OperatorInterventionData
except ImportError:
    class OperatorInterventionData(BaseModel):
        instruction: str = Field(min_length=1)
        purpose: str = "manual_intervention"
        requested_by: str = "operator"
        target_generation: int | None = Field(default=None, ge=0)
        metadata: dict = Field(default_factory=dict)

logger = logging.getLogger(__name__)

# This will be injected by main.py
app_state = {
    "router": None,
    "executor": None,
    "arbiter": None,
    "task_graph": None,
    "active_jobs": {},
    "runtime_state": {},
    "control_queue": None,
    "operator_client": None,
}

class WebhookPayload(BaseModel):
    event_id: str
    type: str
    source_id: str
    ts: str


class ControlRequest(BaseModel):
    reason: str = ""


class InterventionRequest(BaseModel):
    instruction: str
    purpose: str = "manual_intervention"
    requested_by: str = "operator"
    target_generation: int | None = Field(default=None, ge=0)
    metadata: dict = Field(default_factory=dict)
    wait: bool = True
    timeout_seconds: int = Field(default=1800, ge=1, le=7200)


app = FastAPI(title="Palimpsest Supervisor")

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/status")
def status():
    arbiter = app_state.get("arbiter")
    router = app_state.get("router")
    task_graph = app_state.get("task_graph")
    active_jobs = app_state.get("active_jobs", {})
    runtime_state = app_state.get("runtime_state", {})
    control_queue = app_state.get("control_queue")
    queue_size = 0
    if control_queue is not None:
        try:
            queue_size = control_queue.qsize()
        except Exception:
            queue_size = 0

    return {
        "arbiter_state": arbiter.state.value if arbiter else "unknown",
        "active_generation": arbiter.active_generation if arbiter else 0,
        "queue_length": len(router._queue) if router else 0,
        "ready_task_count": len(task_graph.ready_tasks()) if task_graph else 0,
        "control_queue_length": queue_size,
        "active_jobs": active_jobs,
        "paused": arbiter.paused if arbiter else False,
        "consecutive_failures": arbiter.consecutive_failures if arbiter else 0,
        "last_job_status": arbiter.last_job_status if arbiter else "",
    }

@app.post("/webhook")
async def receive_webhook(payload: WebhookPayload, request: Request):
    logger.info(f"Received webhook for event {payload.event_id} ({payload.type})")
    
    # Normally we would fetch the full event from EventStore here if needed,
    # but for MVS Phase 1 we rely on the Supervisor's main loop Poller to fetch
    # the actual event content, and just use the webhook to trigger an immediate poll.
    
    # A real robust implementation would pass the event ID to the queue and let the worker fetch it.
    # To keep it simple, we just acknowledge receipt. The main loop will poll very shortly.
    return {"status": "received"}


def _enqueue_control(action: str, reason: str) -> dict:
    control_queue = app_state.get("control_queue")
    if control_queue is None:
        raise HTTPException(status_code=503, detail="control queue unavailable")
    payload = {"action": action, "reason": reason}
    control_queue.put(payload)
    return payload


def _wait_for_intervention_end(client, intervention_event_id: str, timeout_seconds: int = 1800, poll_seconds: float = 2.0):
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        events = client.query(type=OPERATOR_INTERVENTION_ENDED, limit=200, order="desc")
        for event in events:
            data = event.data if isinstance(event.data, dict) else {}
            if str(data.get("intervention_event_id", "")) == intervention_event_id:
                return event
        time.sleep(poll_seconds)
    return None


@app.post("/control/pause")
def control_pause(req: ControlRequest):
    payload = _enqueue_control("pause", req.reason)
    return {"status": "queued", **payload}


@app.post("/control/resume")
def control_resume(req: ControlRequest):
    payload = _enqueue_control("resume", req.reason)
    return {"status": "queued", **payload}


@app.post("/control/dispatch")
def control_dispatch(req: ControlRequest):
    payload = _enqueue_control("dispatch", req.reason)
    return {"status": "queued", **payload}


@app.post("/control/intervene")
def control_intervene(req: InterventionRequest):
    operator_client = app_state.get("operator_client")
    if operator_client is None:
        raise HTTPException(status_code=503, detail="operator client unavailable")

    payload = OperatorInterventionData(
        instruction=req.instruction,
        purpose=req.purpose,
        requested_by=req.requested_by,
        target_generation=req.target_generation,
        metadata=req.metadata,
    )
    event = operator_client.append(OPERATOR_INTERVENTION, payload.model_dump())
    logger.warning(
        "Operator intervention emitted: event_id=%s requested_by=%s purpose=%s",
        event.id,
        payload.requested_by,
        payload.purpose,
    )
    response = {
        "status": "emitted",
        "event_id": event.id,
        "type": event.type,
        "source_id": event.source_id,
        "data": payload.model_dump(),
    }
    if not req.wait:
        return response

    ended = _wait_for_intervention_end(
        operator_client,
        intervention_event_id=str(event.id),
        timeout_seconds=req.timeout_seconds,
    )
    if ended is None:
        raise HTTPException(
            status_code=504,
            detail=f"timeout waiting for intervention result: event_id={event.id}",
        )

    return {
        **response,
        "status": "completed",
        "result_event_id": ended.id,
        "result_type": ended.type,
        "result_data": ended.data,
    }
