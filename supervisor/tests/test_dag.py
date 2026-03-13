from __future__ import annotations

from palimpsest_contracts.models import TaskCreatedData

from supervisor.dag import TaskGraph, TaskStatus


def _task(task_id: str, deps: list[str], *, plan_id: str = "plan-1", target_ref: str | None = None) -> TaskCreatedData:
    payload = {
        "task_id": task_id,
        "plan_id": plan_id,
        "description": f"task {task_id}",
        "dependencies": deps,
        "git_target": {
            "repo_url": "git@example.com:palimpsest-v2/supervisor.git",
            "source_ref": "main",
        },
        "prompt_ref": f"prompt://{task_id}",
        "retry_policy": {"max_attempts": 2, "backoff_seconds": 0},
    }
    if target_ref:
        payload["git_target"]["target_ref"] = target_ref
    return TaskCreatedData.model_validate(payload)


def test_task_graph_ready_tasks_follow_dependency_order():
    graph = TaskGraph()
    graph.upsert_task(_task("task-A", []))
    graph.upsert_task(_task("task-B", ["task-A"]))
    graph.upsert_task(_task("task-C", ["task-A"]))

    assert [task.task_id for task in graph.ready_tasks()] == ["task-A"]

    graph.mark_running("task-A", job_id="job-A")
    assert graph.ready_tasks() == []

    graph.mark_completed("task-A")
    assert [task.task_id for task in graph.ready_tasks()] == ["task-B", "task-C"]


def test_task_graph_retry_and_failure_path():
    graph = TaskGraph()
    graph.upsert_task(_task("task-A", []))

    task = graph.ready_tasks()[0]
    graph.mark_running(task.task_id, job_id="job-1")
    assert graph.status_of(task.task_id) == TaskStatus.RUNNING

    should_retry = graph.mark_failed(task.task_id, reason="boom")
    assert should_retry is True
    assert graph.status_of(task.task_id) == TaskStatus.PENDING

    graph.mark_running(task.task_id, job_id="job-2")
    should_retry = graph.mark_failed(task.task_id, reason="boom again")
    assert should_retry is False
    assert graph.status_of(task.task_id) == TaskStatus.FAILED


def test_task_graph_plan_completion_requires_all_tasks_completed():
    graph = TaskGraph()
    graph.upsert_task(_task("task-A", []))
    graph.upsert_task(_task("task-B", ["task-A"]))

    assert graph.plan_completed("plan-1") is False

    graph.mark_running("task-A", job_id="job-A")
    graph.mark_completed("task-A")
    assert graph.plan_completed("plan-1") is False

    graph.mark_running("task-B", job_id="job-B")
    graph.mark_completed("task-B")
    assert graph.plan_completed("plan-1") is True


def test_mark_abandoned_transitions_task_to_abandoned_status():
    graph = TaskGraph()
    graph.upsert_task(_task("task-A", []))
    graph.mark_running("task-A", job_id="job-A")

    graph.mark_abandoned("task-A", reason="replan")

    assert graph.status_of("task-A") == TaskStatus.ABANDONED


def test_abandoned_tasks_do_not_block_plan_completion():
    """Dynamic DAG: when plan agent abandons task-A and creates task-B instead,
    plan completes when task-B finishes — abandoned tasks are excluded."""
    graph = TaskGraph()
    graph.upsert_task(_task("task-A", []))
    graph.mark_running("task-A", job_id="job-A")
    graph.mark_abandoned("task-A", reason="replan")

    # Plan agent dynamically adds a replacement task (no dependency on abandoned task-A)
    graph.upsert_task(_task("task-B", []))
    assert graph.plan_completed("plan-1") is False

    graph.mark_running("task-B", job_id="job-B")
    graph.mark_completed("task-B")
    assert graph.plan_completed("plan-1") is True


def test_abandoned_task_does_not_count_as_plan_failed():
    graph = TaskGraph()
    graph.upsert_task(_task("task-A", []))
    graph.mark_running("task-A", job_id="job-A")
    graph.mark_abandoned("task-A", reason="replan")

    assert graph.plan_failed("plan-1") is False


def test_ready_tasks_warns_on_orphaned_dependency(caplog):
    """Task whose dependency is not in the graph blocks forever; a warning is emitted."""
    import logging
    graph = TaskGraph()
    graph.upsert_task(_task("task-B", ["task-A"]))  # task-A not in graph

    with caplog.at_level(logging.WARNING, logger="supervisor.dag"):
        ready = graph.ready_tasks()

    assert ready == []
    assert "task-A" in caplog.text


def test_k8s_executor_sets_git_env_vars(monkeypatch):
    """K8s executor must pass GIT_* env vars identical to SubprocessExecutor."""
    import types

    # Capture every V1EnvVar(name=, value=) call
    captured_env: dict[str, str] = {}

    class CapturingEnvVar:
        def __init__(self, name, value):
            captured_env[name] = value
            self.name = name
            self.value = value

    def _ns(**kwargs):
        return types.SimpleNamespace(**kwargs)

    class _FakeBatchV1:
        def create_namespaced_job(self, namespace, body):
            pass

    class _FakeCoreV1:
        pass

    # Use SimpleNamespace so attributes are plain values, not bound methods.
    fake_k8s_client = types.SimpleNamespace(
        V1EnvVar=CapturingEnvVar,
        V1Container=_ns,
        V1PodTemplateSpec=_ns,
        V1PodSpec=_ns,
        V1ObjectMeta=_ns,
        V1Job=_ns,
        V1JobSpec=_ns,
        V1Volume=_ns,
        V1PersistentVolumeClaimVolumeSource=_ns,
        V1ConfigMapVolumeSource=_ns,
        V1SecretVolumeSource=_ns,
        V1VolumeMount=_ns,
        BatchV1Api=_FakeBatchV1,
        CoreV1Api=_FakeCoreV1,
    )

    class FakeK8sConfig:
        class ConfigException(Exception):
            pass
        @staticmethod
        def load_incluster_config():
            pass

    import supervisor.executor as executor_mod
    monkeypatch.setattr(executor_mod, "k8s_client", fake_k8s_client)
    monkeypatch.setattr(executor_mod, "k8s_config", FakeK8sConfig())

    from supervisor.executor import K8sJobExecutor
    executor = K8sJobExecutor.__new__(K8sJobExecutor)
    executor.namespace = "palimpsest"
    executor.batch_v1 = _FakeBatchV1()
    executor.core_v1 = _FakeCoreV1()

    git_coordinates = {
        "repo_url": "git@example.com:palimpsest-v2/agent.git",
        "source_ref": "main",
        "target_ref": "task/42",
    }
    executor.launch(
        agent_id="agent-gen1",
        generation=1,
        trigger_event_id="evt-1",
        env={},
        workspace_ref="main",
        runtime_image="runtime:v1",
        turn_id="turn-1",
        job_id="job-1",
        git_coordinates=git_coordinates,
    )

    assert captured_env.get("GIT_REPO_URL") == "git@example.com:palimpsest-v2/agent.git", \
        f"GIT_REPO_URL missing or wrong. Got: {captured_env}"
    assert captured_env.get("GIT_SOURCE_REF") == "main"
    assert captured_env.get("GIT_TARGET_REF") == "task/42"
    assert captured_env.get("GIT_FLOW_TYPE") == "write"
    assert captured_env.get("GIT_JOB_BRANCH") == "job/job-1"
