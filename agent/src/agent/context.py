"""Constitution reader and system prompt builder."""
from __future__ import annotations

import subprocess
from pathlib import Path


def read_text_file(path: str) -> str:
    """Read a UTF-8 text file. Returns empty string if not found."""
    p = Path(path)
    if not p.exists():
        return ""
    return p.read_text(encoding="utf-8", errors="replace")


def read_workspace_snapshot(workspace_path: str) -> str:
    """Describe the current persistent workspace state for the agent."""
    workspace = Path(workspace_path)
    if not workspace.exists():
        return "Workspace path does not exist yet."
    if not (workspace / ".git").exists():
        return "Workspace exists but is not a git repository yet."

    branch = _run_git(["git", "rev-parse", "--abbrev-ref", "HEAD"], workspace)
    status = _run_git(["git", "status", "--short"], workspace)
    diff = _run_git(["git", "diff", "--stat"], workspace)

    parts = [
        "## Persistent Workspace Continuity",
        "This workspace is persistent across jobs. Treat existing files and uncommitted changes as inherited state, not disposable scratch data.",
        f"- Branch: `{branch or 'unknown'}`",
    ]
    if status:
        parts.append(f"- git status --short:\n```\n{status[:1200]}\n```")
    else:
        parts.append("- git status --short: clean")
    if diff:
        parts.append(f"- git diff --stat:\n```\n{diff[:1200]}\n```")

    parts.append(
        "Before making changes, inspect inherited work, preserve useful progress, and avoid discarding uncommitted edits unless you explicitly decide they are obsolete."
    )
    return "\n\n".join(parts)


def build_system_prompt(
    constitution: str,
    system_prompt: str,
    identity: str,
    context: str,
    trigger_type: str,
    agent_id: str,
    generation: int,
    workspace_snapshot: str,
) -> str:
    """Assemble the system prompt from constitution + context + generational metadata."""
    parts: list[str] = []

    if constitution:
        parts.append(constitution.strip())

    if system_prompt:
        parts.append(system_prompt.strip())

    if identity:
        parts.append(identity.strip())

    parts.append(
        f"## Generational Identity\n\n"
        f"- Agent ID: `{agent_id}`\n"
        f"- Generation: {generation}\n"
        f"- Triggered by: `{trigger_type}`"
    )

    if workspace_snapshot:
        parts.append(workspace_snapshot.strip())

    if context:
        parts.append(f"## Context\n\n{context.strip()}")

    return "\n\n---\n\n".join(parts)


def _run_git(command: list[str], cwd: Path) -> str:
    result = subprocess.run(command, cwd=str(cwd), capture_output=True, text=True)
    if result.returncode != 0:
        return ""
    return (result.stdout or "").strip()
