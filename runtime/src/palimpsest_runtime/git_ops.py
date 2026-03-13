"""Thin git helpers for runtime."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


class GitError(RuntimeError):
    pass


def prepare_workspace(workspace_dir: str, preserve_workspace: bool = False) -> Path:
    workspace = Path(workspace_dir)
    if workspace.exists() and not preserve_workspace:
        shutil.rmtree(workspace)
    workspace.parent.mkdir(parents=True, exist_ok=True)
    return workspace


def checkout_repo(
    repo_url: str,
    workspace_dir: str,
    source_ref: str = "",
    preserve_workspace: bool = False,
) -> Path:
    workspace = prepare_workspace(workspace_dir, preserve_workspace=preserve_workspace)
    if preserve_workspace and (workspace / ".git").exists():
        return workspace

    _run(["git", "clone", repo_url, str(workspace)], cwd=workspace.parent)

    if source_ref:
        _run(["git", "checkout", source_ref], cwd=workspace)

    return workspace


def _run(command: list[str], cwd: Path) -> None:
    result = subprocess.run(command, cwd=str(cwd), capture_output=True, text=True)
    if result.returncode != 0:
        stderr = (result.stderr or result.stdout or "git command failed").strip()
        raise GitError(stderr)
