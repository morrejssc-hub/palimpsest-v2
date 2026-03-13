import logging
import os
import subprocess
from enum import Enum
from typing import Dict, Protocol
from uuid import uuid4

try:
    from kubernetes import client as k8s_client, config as k8s_config
except ImportError:
    k8s_client = None
    k8s_config = None

logger = logging.getLogger(__name__)


class JobStatus(Enum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNKNOWN = "unknown"


class Executor(Protocol):
    def launch(
        self,
        agent_id: str,
        generation: int,
        trigger_event_id: str,
        env: dict[str, str],
        workspace_ref: str = "",
        runtime_image: str = "",
        turn_id: str = "",
        job_id: str = "",
        git_coordinates: dict[str, str] | None = None,
    ) -> str:
        ...

    def status(self, job_id: str) -> JobStatus:
        ...

    def diagnose(self, job_id: str) -> str:
        ...

    def cleanup(self, job_id: str) -> None:
        ...

    def discover_active_jobs(self) -> list[str]:
        ...


class SubprocessExecutor:
    def __init__(self, agent_command: str):
        self.agent_command = agent_command
        self._jobs: Dict[str, subprocess.Popen] = {}

    def launch(
        self,
        agent_id: str,
        generation: int,
        trigger_event_id: str,
        env: dict[str, str],
        workspace_ref: str = "",
        runtime_image: str = "",
        turn_id: str = "",
        job_id: str = "",
        git_coordinates: dict[str, str] | None = None,
    ) -> str:
        import shlex
        import sys

        resolved_job_id = job_id or f"job-{agent_id}-{uuid4().hex[:8]}"
        cmd = shlex.split(self.agent_command, posix=sys.platform != "win32") + [
            "--trigger-event-id", trigger_event_id,
            "--agent-id", agent_id,
            "--generation", str(generation),
            "--turn-id", turn_id,
            "--job-id", resolved_job_id,
        ]

        resolved_coordinates = git_coordinates or {}
        source_ref = resolved_coordinates.get("source_ref", workspace_ref)
        target_ref = resolved_coordinates.get("target_ref", "")
        repo_url = resolved_coordinates.get("repo_url", "")
        flow_type = "write" if target_ref else "read"
        job_branch = f"job/{resolved_job_id}" if flow_type == "write" else ""

        job_env = {
            **os.environ,
            **env,
            "GIT_REPO_URL": repo_url,
            "GIT_SOURCE_REF": source_ref,
            "GIT_TARGET_REF": target_ref,
            "GIT_FLOW_TYPE": flow_type,
            "GIT_JOB_BRANCH": job_branch,
        }
        logger.info(f"Launching {resolved_job_id} with cmd: {' '.join(cmd)}")
        proc = subprocess.Popen(cmd, env=job_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self._jobs[resolved_job_id] = proc
        return resolved_job_id

    def status(self, job_id: str) -> JobStatus:
        proc = self._jobs.get(job_id)
        if not proc:
            return JobStatus.UNKNOWN
        ret = proc.poll()
        if ret is None:
            return JobStatus.RUNNING
        return JobStatus.SUCCEEDED if ret == 0 else JobStatus.FAILED

    def diagnose(self, job_id: str) -> str:
        proc = self._jobs.get(job_id)
        if not proc:
            return "subprocess job not found"
        ret = proc.poll()
        stdout, stderr = proc.communicate(timeout=1) if ret is not None else ("", "")
        parts = [f"exit_code={ret}"]
        if stderr:
            parts.append(f"stderr={stderr[-1000:]}")
        if stdout:
            parts.append(f"stdout={stdout[-1000:]}")
        return " | ".join(parts)

    def cleanup(self, job_id: str) -> None:
        self._jobs.pop(job_id, None)

    def discover_active_jobs(self) -> list[str]:
        active = []
        for job_id, proc in self._jobs.items():
            if proc.poll() is None:
                active.append(job_id)
        return active


class K8sJobExecutor:
    def __init__(self, namespace: str = "palimpsest"):
        self.namespace = namespace
        if not k8s_client:
            raise RuntimeError("kubernetes python client is not installed.")
        try:
            k8s_config.load_incluster_config()
        except k8s_config.ConfigException:
            logger.warning("Could not load in-cluster config, falling back to kubeconfig.")
            k8s_config.load_kube_config()

        self.batch_v1 = k8s_client.BatchV1Api()
        self.core_v1 = k8s_client.CoreV1Api()

    def launch(
        self,
        agent_id: str,
        generation: int,
        trigger_event_id: str,
        env: dict[str, str],
        workspace_ref: str = "",
        runtime_image: str = "",
        turn_id: str = "",
        job_id: str = "",
        git_coordinates: dict[str, str] | None = None,
    ) -> str:
        resolved_job_id = job_id or f"job-{agent_id}-{uuid4().hex[:8]}"
        resolved_coordinates = git_coordinates or {}
        repo_url = resolved_coordinates.get("repo_url") or os.environ.get(
            "AGENT_REPO_URL",
            "git@gitea.guan810.uno:palimpsest-v2/agent.git",
        )
        source_ref = resolved_coordinates.get("source_ref") or workspace_ref or os.environ.get("AGENT_REPO_REF", "master")
        target_ref = resolved_coordinates.get("target_ref", "")
        runtime_repo_sha = os.environ.get("AGENT_REPO_SHA", "")
        runtime_container_image = runtime_image or os.environ.get("RUNTIME_IMAGE", "palimpsest-runtime:latest")
        ssh_secret_name = os.environ.get("AGENT_GIT_SSH_SECRET", "agent-git-ssh")
        workspace_pvc_name = os.environ.get("AGENT_WORKSPACE_PVC", "agent-workspace")
        workspace_dir = "/workspace/repo"
        entry_command = (
            "uv run python -m agent.main "
            f"--trigger-event-id {trigger_event_id} "
            f"--agent-id {agent_id} "
            f"--generation {generation} "
            f"--turn-id {turn_id} "
            f"--job-id {resolved_job_id}"
        )

        logger.info(
            f"Launching K8s Job {resolved_job_id} for Gen {generation} "
            f"(runtime_image: {runtime_container_image}, workspace: {repo_url}@{source_ref or runtime_repo_sha})"
        )

        job_env = {
            **env,
            "WORKSPACE_PATH": workspace_dir,
            "GIT_SSH_COMMAND": "ssh -F /root/.ssh/config",
            "REPO_URL": repo_url,
            "REPO_REF": source_ref,
            "REPO_SHA": runtime_repo_sha,
            "WORKSPACE_DIR": workspace_dir,
            "ENTRY_COMMAND": entry_command,
            "PRESERVE_WORKSPACE": "1",
            "SOURCE_REF": source_ref,
            "TARGET_REF": target_ref,
            "JOB_ID": resolved_job_id,
            "GIT_REPO_URL": repo_url,
            "GIT_SOURCE_REF": source_ref,
            "GIT_TARGET_REF": target_ref,
            "GIT_FLOW_TYPE": "write" if target_ref else "read",
            "GIT_JOB_BRANCH": f"job/{resolved_job_id}" if target_ref else "",
        }
        env_vars = [k8s_client.V1EnvVar(name=k, value=str(v)) for k, v in job_env.items()]

        main_container = k8s_client.V1Container(
            name="runtime",
            image=runtime_container_image,
            image_pull_policy="IfNotPresent",
            command=["python", "-m", "palimpsest_runtime", "run"],
            env=env_vars,
            volume_mounts=[
                k8s_client.V1VolumeMount(name="workspace-volume", mount_path="/workspace"),
                k8s_client.V1VolumeMount(name="constitution-volume", mount_path="/constitution", read_only=True),
                k8s_client.V1VolumeMount(name="agent-git-ssh", mount_path="/root/.ssh", read_only=True),
            ],
        )

        template = k8s_client.V1PodTemplateSpec(
            metadata=k8s_client.V1ObjectMeta(labels={"job-name": resolved_job_id, "turn-id": turn_id}),
            spec=k8s_client.V1PodSpec(
                restart_policy="Never",
                containers=[main_container],
                volumes=[
                    k8s_client.V1Volume(
                        name="workspace-volume",
                        persistent_volume_claim=k8s_client.V1PersistentVolumeClaimVolumeSource(claim_name=workspace_pvc_name),
                    ),
                    k8s_client.V1Volume(name="constitution-volume", config_map=k8s_client.V1ConfigMapVolumeSource(name="constitution-cm")),
                    k8s_client.V1Volume(
                        name="agent-git-ssh",
                        secret=k8s_client.V1SecretVolumeSource(secret_name=ssh_secret_name, default_mode=0o400),
                    ),
                ],
            ),
        )

        job = k8s_client.V1Job(
            api_version="batch/v1",
            kind="Job",
            metadata=k8s_client.V1ObjectMeta(name=resolved_job_id, labels={"turn-id": turn_id}),
            spec=k8s_client.V1JobSpec(template=template, backoff_limit=0, ttl_seconds_after_finished=3600),
        )

        self.batch_v1.create_namespaced_job(namespace=self.namespace, body=job)
        return resolved_job_id

    def status(self, job_id: str) -> JobStatus:
        try:
            job = self.batch_v1.read_namespaced_job(name=job_id, namespace=self.namespace)
            if job.status.succeeded and job.status.succeeded > 0:
                return JobStatus.SUCCEEDED
            if job.status.failed and job.status.failed > 0:
                return JobStatus.FAILED
            return JobStatus.RUNNING
        except k8s_client.ApiException as e:
            if e.status == 404:
                return JobStatus.UNKNOWN
            logger.error(f"Error fetching job status for {job_id}: {e}")
            return JobStatus.UNKNOWN

    def diagnose(self, job_id: str) -> str:
        parts: list[str] = []
        try:
            job = self.batch_v1.read_namespaced_job(name=job_id, namespace=self.namespace)
            for condition in job.status.conditions or []:
                parts.append(f"job_condition={condition.type}:{condition.status}:{condition.reason or ''}:{condition.message or ''}")
        except k8s_client.ApiException as e:
            if e.status == 404:
                return "job not found"
            parts.append(f"job_read_error={e}")

        try:
            pods = self.core_v1.list_namespaced_pod(namespace=self.namespace, label_selector=f"job-name={job_id}").items
            if not pods:
                parts.append("pod=not_found")
            for pod in pods:
                parts.append(f"pod={pod.metadata.name}:phase={pod.status.phase}")
                for cs in pod.status.container_statuses or []:
                    term = cs.state.terminated if cs.state else None
                    waiting = cs.state.waiting if cs.state else None
                    if term:
                        parts.append(
                            f"container={cs.name}:reason={term.reason or ''}:exit_code={term.exit_code}:message={term.message or ''}"
                        )
                    elif waiting:
                        parts.append(f"container={cs.name}:waiting={waiting.reason or ''}:{waiting.message or ''}")
                try:
                    log_text = self.core_v1.read_namespaced_pod_log(name=pod.metadata.name, namespace=self.namespace, tail_lines=80)
                    if log_text:
                        parts.append(f"logs={log_text[-1500:]}")
                except k8s_client.ApiException as e:
                    parts.append(f"log_read_error={e}")
        except k8s_client.ApiException as e:
            parts.append(f"pod_list_error={e}")
        return " | ".join(parts)[:4000]

    def cleanup(self, job_id: str) -> None:
        try:
            self.batch_v1.delete_namespaced_job(name=job_id, namespace=self.namespace, propagation_policy="Background")
            logger.info(f"Cleaned up k8s job {job_id}")
        except k8s_client.ApiException as e:
            if e.status != 404:
                logger.error(f"Failed to cleanup k8s job {job_id}: {e}")

    def discover_active_jobs(self) -> list[str]:
        try:
            jobs = self.batch_v1.list_namespaced_job(namespace=self.namespace).items
        except k8s_client.ApiException as e:
            logger.error(f"Failed to list jobs while discovering active jobs: {e}")
            return []
        active: list[str] = []
        for job in jobs:
            name = job.metadata.name or ""
            if not name.startswith("job-agent-gen"):
                continue
            if (job.status.active or 0) > 0:
                active.append(name)
        return active
