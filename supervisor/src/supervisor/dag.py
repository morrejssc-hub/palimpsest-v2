"""Generic DAG task graph used by supervisor scheduling."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import StrEnum

from palimpsest_contracts.models import TaskCreatedData

logger = logging.getLogger(__name__)


class TaskStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    ABANDONED = "abandoned"


@dataclass(slots=True)
class TaskNode:
    task: TaskCreatedData
    status: TaskStatus = TaskStatus.PENDING
    attempts: int = 0
    active_job_id: str = ""
    last_reason: str = ""

    @property
    def max_attempts(self) -> int:
        return max(1, self.task.retry_policy.max_attempts)


class TaskGraph:
    def __init__(self) -> None:
        self._tasks: dict[str, TaskNode] = {}

    def upsert_task(self, task: TaskCreatedData) -> None:
        existing = self._tasks.get(task.task_id)
        if existing is None:
            self._tasks[task.task_id] = TaskNode(task=task)
            return
        # Keep runtime status/attempt counters; only refresh immutable task payload.
        existing.task = task

    def get(self, task_id: str) -> TaskNode | None:
        return self._tasks.get(task_id)

    def ready_tasks(self) -> list[TaskCreatedData]:
        ready: list[TaskCreatedData] = []
        for task_id in sorted(self._tasks.keys()):
            node = self._tasks[task_id]
            if node.status != TaskStatus.PENDING:
                continue
            all_deps_met = True
            for dep in node.task.dependencies:
                dep_node = self._tasks.get(dep)
                if dep_node is None:
                    logger.warning(
                        "Task %s depends on %s which is not in the task graph; "
                        "task will block until dependency is registered.",
                        task_id, dep,
                    )
                    all_deps_met = False
                elif dep_node.status != TaskStatus.COMPLETED:
                    all_deps_met = False
            if all_deps_met:
                ready.append(node.task)
        return ready

    def mark_running(self, task_id: str, *, job_id: str) -> None:
        node = self._tasks.get(task_id)
        if node is None:
            return
        node.status = TaskStatus.RUNNING
        node.active_job_id = job_id
        node.attempts += 1

    def mark_completed(self, task_id: str) -> None:
        node = self._tasks.get(task_id)
        if node is None:
            return
        node.status = TaskStatus.COMPLETED
        node.active_job_id = ""
        node.last_reason = ""

    def mark_failed(self, task_id: str, *, reason: str = "") -> bool:
        node = self._tasks.get(task_id)
        if node is None:
            return False
        node.active_job_id = ""
        node.last_reason = reason
        if node.attempts < node.max_attempts:
            node.status = TaskStatus.PENDING
            return True
        node.status = TaskStatus.FAILED
        return False

    def mark_abandoned(self, task_id: str, *, reason: str = "") -> None:
        node = self._tasks.get(task_id)
        if node is None:
            return
        node.active_job_id = ""
        node.last_reason = reason
        node.status = TaskStatus.ABANDONED

    def mark_failed_terminal(self, task_id: str, *, reason: str = "") -> None:
        node = self._tasks.get(task_id)
        if node is None:
            return
        node.active_job_id = ""
        node.last_reason = reason
        node.status = TaskStatus.FAILED

    def status_of(self, task_id: str) -> TaskStatus | None:
        node = self._tasks.get(task_id)
        return None if node is None else node.status

    def task_ids_for_plan(self, plan_id: str) -> list[str]:
        return sorted(task_id for task_id, node in self._tasks.items() if node.task.plan_id == plan_id)

    def plan_completed(self, plan_id: str) -> bool:
        task_ids = self.task_ids_for_plan(plan_id)
        if not task_ids:
            return False
        active_task_ids = [
            tid for tid in task_ids
            if self._tasks[tid].status != TaskStatus.ABANDONED
        ]
        if not active_task_ids:
            return False
        return all(self._tasks[tid].status == TaskStatus.COMPLETED for tid in active_task_ids)

    def plan_failed(self, plan_id: str) -> bool:
        task_ids = self.task_ids_for_plan(plan_id)
        if not task_ids:
            return False
        return any(self._tasks[task_id].status == TaskStatus.FAILED for task_id in task_ids)
