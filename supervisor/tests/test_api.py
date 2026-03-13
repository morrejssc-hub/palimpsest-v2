import queue
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from supervisor.api import app, app_state


def test_control_resume_enqueues_command():
    q: "queue.Queue[dict]" = queue.Queue()
    app_state["control_queue"] = q

    client = TestClient(app)
    resp = client.post("/control/resume", json={"reason": "operator test"})

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["status"] == "queued"
    assert payload["action"] == "resume"
    assert payload["reason"] == "operator test"

    queued = q.get_nowait()
    assert queued["action"] == "resume"
    assert queued["reason"] == "operator test"


def test_status_exposes_control_queue_length():
    q: "queue.Queue[dict]" = queue.Queue()
    q.put({"action": "pause", "reason": "x"})
    app_state["control_queue"] = q
    app_state["runtime_state"] = {"paused": False, "consecutive_failures": 0, "last_job_status": ""}
    app_state["active_jobs"] = {}
    app_state["arbiter"] = SimpleNamespace(
        state=SimpleNamespace(value="idle"),
        active_generation=7,
        paused=True,
        consecutive_failures=2,
        last_job_status="job_observed_failed",
    )
    app_state["router"] = None

    client = TestClient(app)
    resp = client.get("/status")

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["control_queue_length"] == 1
    assert payload["active_generation"] == 7
    assert payload["paused"] is True
    assert payload["consecutive_failures"] == 2
    assert payload["last_job_status"] == "job_observed_failed"


def test_control_intervene_emits_operator_event():
    q: "queue.Queue[dict]" = queue.Queue()
    client_mock = MagicMock()
    client_mock.append.return_value = SimpleNamespace(
        id="evt-operator-1",
        type="operator_intervention",
        source_id="operator",
    )
    app_state["control_queue"] = q
    app_state["operator_client"] = client_mock

    client = TestClient(app)
    resp = client.post(
        "/control/intervene",
        json={
            "instruction": "create and push a test tag",
            "purpose": "tag_ci_probe",
            "wait": False,
        },
    )

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["status"] == "emitted"
    assert payload["event_id"] == "evt-operator-1"
    assert payload["type"] == "operator_intervention"
    assert payload["source_id"] == "operator"
    assert payload["data"]["instruction"] == "create and push a test tag"
    assert payload["data"]["purpose"] == "tag_ci_probe"

    client_mock.append.assert_called_once()
    args, _kwargs = client_mock.append.call_args
    assert args[0] == "operator_intervention"
    assert args[1]["instruction"] == "create and push a test tag"


def test_control_intervene_waits_and_returns_completion():
    q: "queue.Queue[dict]" = queue.Queue()
    client_mock = MagicMock()
    client_mock.append.return_value = SimpleNamespace(
        id="evt-operator-2",
        type="operator_intervention",
        source_id="operator",
    )
    client_mock.query.return_value = [
        SimpleNamespace(
            id="evt-operator-end-2",
            type="operator_intervention_ended",
            data={
                "intervention_event_id": "evt-operator-2",
                "status": "succeeded",
                "final_output": "tag pushed",
            },
        )
    ]
    app_state["control_queue"] = q
    app_state["operator_client"] = client_mock

    client = TestClient(app)
    resp = client.post(
        "/control/intervene",
        json={
            "instruction": "run probe",
            "purpose": "smoke",
            "wait": True,
            "timeout_seconds": 5,
        },
    )

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["status"] == "completed"
    assert payload["event_id"] == "evt-operator-2"
    assert payload["result_event_id"] == "evt-operator-end-2"
    assert payload["result_data"]["status"] == "succeeded"
