"""Process launch helpers for runtime."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .config import GitCoordinates


def launch(entry_command: str, workspace: Path, *, coordinates: GitCoordinates | None = None) -> int:
    env = os.environ.copy()
    env["WORKSPACE_DIR"] = str(workspace)
    if coordinates is not None:
        env["GIT_REPO_URL"] = coordinates.repo_url
        env["GIT_SOURCE_REF"] = coordinates.source_ref
        env["GIT_TARGET_REF"] = coordinates.target_ref or ""
        env["GIT_FLOW_TYPE"] = coordinates.flow_type
        env["GIT_JOB_BRANCH"] = coordinates.job_branch
    completed = subprocess.run(entry_command, cwd=str(workspace), env=env, shell=True)
    return completed.returncode
