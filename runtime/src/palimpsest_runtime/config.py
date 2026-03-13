"""Runtime configuration from CLI args and environment."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class GitCoordinates:
    repo_url: str
    source_ref: str = ""
    target_ref: str | None = None
    job_id: str = ""

    @property
    def flow_type(self) -> str:
        return "write" if (self.target_ref or "").strip() else "read"

    @property
    def job_branch(self) -> str:
        if self.flow_type != "write" or not self.job_id.strip():
            return ""
        return f"job/{self.job_id.strip()}"


@dataclass
class RuntimeConfig:
    coordinates: GitCoordinates
    workspace_dir: str
    entry_command: str
    preserve_workspace: bool = False


def load_config(
    repo_url: str = "",
    source_ref: str = "",
    target_ref: str = "",
    job_id: str = "",
    repo_ref: str = "",
    repo_sha: str = "",
    workspace_dir: str = "",
    entry_command: str = "",
) -> RuntimeConfig:
    resolved_repo_url = repo_url or os.environ.get("REPO_URL", "")
    resolved_source_ref = (
        source_ref
        or repo_sha
        or repo_ref
        or os.environ.get("SOURCE_REF", "")
        or os.environ.get("REPO_SHA", "")
        or os.environ.get("REPO_REF", "")
    )
    raw_target_ref = target_ref or os.environ.get("TARGET_REF", "")
    resolved_target_ref = raw_target_ref.strip() or None
    resolved_job_id = job_id or os.environ.get("JOB_ID", "")
    resolved_workspace_dir = workspace_dir or os.environ.get("WORKSPACE_DIR", "/workspace/repo")
    resolved_entry_command = entry_command or os.environ.get("ENTRY_COMMAND", "")
    resolved_preserve_workspace = os.environ.get("PRESERVE_WORKSPACE", "0").lower() in {"1", "true", "yes"}

    if not resolved_repo_url:
        raise ValueError("REPO_URL is required")
    if not resolved_entry_command:
        raise ValueError("ENTRY_COMMAND is required")

    return RuntimeConfig(
        coordinates=GitCoordinates(
            repo_url=resolved_repo_url,
            source_ref=resolved_source_ref,
            target_ref=resolved_target_ref,
            job_id=resolved_job_id,
        ),
        workspace_dir=resolved_workspace_dir,
        entry_command=resolved_entry_command,
        preserve_workspace=resolved_preserve_workspace,
    )
