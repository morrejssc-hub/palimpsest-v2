"""Base tools for the agent.

6 tools (down from V1's 18):
- read_file, write_file (with optional patch mode), list_files, shell
- events_api (EventStore client tool)
- git_commit (stage + test + commit + push for a durable checkpoint)

Schema auto-generated from function signatures + docstrings (V1 pattern).
"""
from __future__ import annotations

import inspect
import json
import shutil
import subprocess
import sys
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, get_args, get_origin, get_type_hints

import httpx
from palimpsest_contracts.events import GIT_CHECKPOINT
from palimpsest_contracts.models import GitCheckpointData


# ── Tool infrastructure ──────────────────────────────────────────────────────

@dataclass
class ToolDef:
    name: str
    schema: dict[str, Any]   # OpenAI function_calling schema
    handler: Callable[..., str]


@dataclass
class ToolContext:
    workspace: Path          # root path for file operations
    eventstore_url: str      # for events_api tool
    agent_id: str
    shell_timeout: int = 30
    explicit_commit_pushed: bool = False
    event_client: Any | None = None
    job_id: str = ""
    target_ref: str = ""


# ── Type coercion helpers (from V1) ─────────────────────────────────────────

_TYPE_MAP: dict[type, str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
}


def _coerce(value: Any, hint: Any) -> Any:
    if value is None:
        return None
    origin = get_origin(hint)
    if origin is not None:
        args = [a for a in get_args(hint) if a is not type(None)]
        if args:
            hint = args[0]
    if isinstance(value, type(hint)) and hint not in (int, float, bool, str):
        return value
    if hint is int and isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            pass
    if hint is bool and isinstance(value, str):
        return value.lower() in ("true", "1", "yes")
    return value


def _build_schema(fn: Callable) -> dict[str, Any]:
    """Build OpenAI function tool schema from signature + docstring."""
    sig = inspect.signature(fn)
    hints = {k: v for k, v in get_type_hints(fn).items() if k != "return"}

    properties: dict[str, Any] = {}
    required: list[str] = []

    for name, param in sig.parameters.items():
        if name == "ctx":
            continue
        hint = hints.get(name)
        json_type = "string"
        if hint is not None:
            origin = get_origin(hint)
            if origin is not None:
                args = [a for a in get_args(hint) if a is not type(None)]
                json_type = _TYPE_MAP.get(args[0], "string") if args else "string"
            else:
                json_type = _TYPE_MAP.get(hint, "string")
        prop: dict[str, Any] = {"type": json_type}
        # Extract per-param description from docstring if present
        properties[name] = prop
        if param.default is inspect.Parameter.empty:
            required.append(name)

    return {
        "type": "function",
        "function": {
            "name": fn.__name__,
            "description": textwrap.dedent(fn.__doc__ or "").strip(),
            "parameters": {
                "type": "object",
                "properties": properties,
                **( {"required": required} if required else {}),
            },
        },
    }


# ── Tool definitions ──────────────────────────────────────────────────────────

def read_file(ctx: ToolContext, path: str, line_numbers: bool = False) -> str:
    """Read a file's content. Path is relative to workspace root.
    Set line_numbers=True to prefix each line with its line number (useful for precise edits)."""
    target = (ctx.workspace / path).resolve()
    # Safety: must stay within workspace
    try:
        target.relative_to(ctx.workspace.resolve())
    except ValueError:
        return f"Error: path '{path}' is outside workspace"
    if not target.exists():
        return f"Error: file not found: {path}"
    try:
        content = target.read_text(encoding="utf-8", errors="replace")
        if line_numbers:
            lines = content.splitlines()
            w = len(str(len(lines)))
            return "\n".join(f"{i+1:>{w}}| {l}" for i, l in enumerate(lines))
        return content
    except Exception as e:
        return f"Error reading {path}: {e}"


def write_file(ctx: ToolContext, path: str, content: str, search: str = "", replace: str = "") -> str:
    """Write content to a file (creates parent dirs if needed). Path relative to workspace.
    If search and replace are provided, performs a targeted patch instead of a full rewrite —
    replaces the first occurrence of 'search' with 'replace'. Use patch mode for small edits to save tokens."""
    target = (ctx.workspace / path).resolve()
    try:
        target.relative_to(ctx.workspace.resolve())
    except ValueError:
        return f"Error: path '{path}' is outside workspace"
    try:
        if search:
            # Patch mode
            if not target.exists():
                return f"Error: file not found for patching: {path}"
            existing = target.read_text(encoding="utf-8", errors="replace")
            if search not in existing:
                return f"Error: search string not found in {path}"
            target.write_text(existing.replace(search, replace, 1), encoding="utf-8")
            return f"OK: patched {path}"
        else:
            # Full write
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8", errors="replace")
            return f"OK: wrote {len(content)} chars to {path}"
    except Exception as e:
        return f"Error writing {path}: {e}"


def list_files(ctx: ToolContext) -> str:
    """List all git-tracked files in the workspace."""
    try:
        result = subprocess.run(
            ["git", "ls-files"],
            cwd=str(ctx.workspace),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
        )
        files = (result.stdout or "").strip()
        return files or "(no tracked files)"
    except Exception as e:
        return f"Error: {e}"


def shell(ctx: ToolContext, command: str, timeout: int = 0) -> str:
    """Execute a shell command in the workspace. Returns stdout + stderr combined.
    timeout: seconds (0 = use default from config, max 300)."""
    effective_timeout = min(max(timeout or ctx.shell_timeout, 5), 300)
    try:
        proc = subprocess.Popen(
            command,
            cwd=str(ctx.workspace),
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            stdout, stderr = proc.communicate(timeout=effective_timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout, stderr = proc.communicate()
            out = ((stdout or "") + (stderr or "")).strip()
            return f"Error: timed out after {effective_timeout}s\n{out}"
        out = ((stdout or "") + (stderr or "")).strip()
        return out or "(no output)"
    except Exception as e:
        return f"Error: {e}"


def events_api(ctx: ToolContext, method: str, endpoint: str, params: str = "{}") -> str:
    """Call the EventStore HTTP API. method: GET or POST.
    endpoint: e.g. /events, /events/stats, /sources.
    params: JSON string — used as query params for GET, request body for POST."""
    try:
        data = json.loads(params) if params else {}
    except json.JSONDecodeError as e:
        return f"Error: invalid JSON in params: {e}"

    url = f"{ctx.eventstore_url.rstrip('/')}{endpoint}"
    try:
        with httpx.Client(timeout=10) as client:
            if method.upper() == "GET":
                resp = client.get(url, params=data)
            elif method.upper() == "POST":
                resp = client.post(url, json=data)
            else:
                return f"Error: unsupported method '{method}'"
            resp.raise_for_status()
            return json.dumps(resp.json(), indent=2, ensure_ascii=False)
    except httpx.HTTPStatusError as e:
        return f"Error {e.response.status_code}: {e.response.text[:300]}"
    except Exception as e:
        return f"Error: {e}"


def git_commit(
    ctx: ToolContext,
    message: str,
    branch: str = "",
    tag: str = "",
    tag_message: str = "",
) -> str:
    """Stage all changes, run tests, and commit on the current branch.
    A reviewed commit/tag anchor is the real input to generational succession.
    Small iterative commits are expected; only approved anchors should finalize a handoff.
    branch: optional branch name to create/switch to before committing.
    tag: optional annotated tag name to create after commit succeeds.
    tag_message: optional tag annotation; defaults to commit message.
    This tool always pushes after a successful commit."""
    try:
        if branch:
            subprocess.run(
                ["git", "checkout", "-B", branch],
                cwd=str(ctx.workspace), capture_output=True, check=True,
            )
        _ensure_git_identity(ctx.workspace)

        # Run tests first. Prefer uv-managed invocation when available because
        # the runtime interpreter may not include test dependencies.
        # Keep this bootstrap list aligned with scripts/run_tests.sh defaults.
        pytest_cmd: list[str]
        if shutil.which("uv"):
            pytest_cmd = [
                "uv",
                "run",
                "--with",
                "pytest",
                "--with",
                "pytest-asyncio",
                "python",
                "-m",
                "pytest",
                "-x",
                "-q",
                "--tb=short",
            ]
        else:
            pytest_cmd = [sys.executable, "-m", "pytest", "-x", "-q", "--tb=short"]

        test_result = subprocess.run(
            pytest_cmd,
            cwd=str(ctx.workspace),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=180,
        )
        if test_result.returncode != 0:
            out = ((test_result.stdout or "") + (test_result.stderr or ""))[:600]
            return f"Tests failed — commit aborted:\n{out}"

        subprocess.run(["git", "add", "-A"], cwd=str(ctx.workspace), check=True)
        result = subprocess.run(
            ["git", "commit", "-m", message],
            cwd=str(ctx.workspace),
            capture_output=True, text=True, encoding="utf-8",
        )
        if result.returncode != 0:
            return f"git commit failed: {(result.stderr or '').strip()}"

        branch_result = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(ctx.workspace),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        current_branch = (branch_result.stdout or "").strip()
        if branch_result.returncode != 0 or not current_branch:
            return f"git push skipped: cannot resolve current branch: {(branch_result.stderr or '').strip()}"

        push_result = subprocess.run(
            ["git", "push", "-u", "origin", current_branch],
            cwd=str(ctx.workspace),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if push_result.returncode != 0:
            return f"git push failed: {(push_result.stderr or push_result.stdout or '').strip()}"

        ctx.explicit_commit_pushed = True
        commit_out = (result.stdout or "").strip()
        push_out = (push_result.stdout or push_result.stderr or "").strip()
        sha_result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(ctx.workspace),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        commit_sha = (sha_result.stdout or "").strip() if sha_result.returncode == 0 else ""
        checkpoint_error = ""
        if ctx.event_client is not None and commit_sha:
            checkpoint = GitCheckpointData(
                job_id=ctx.job_id,
                job_branch=current_branch,
                commit_sha=commit_sha,
                target_ref=ctx.target_ref,
            )
            try:
                ctx.event_client.append(GIT_CHECKPOINT, checkpoint.model_dump())
            except Exception as exc:  # pragma: no cover - logging path
                checkpoint_error = str(exc)
        if not tag:
            if checkpoint_error:
                return f"OK: {commit_out}\nPUSH: {push_out}\nCHECKPOINT_ERROR: {checkpoint_error}"
            return f"OK: {commit_out}\nPUSH: {push_out}"

        check_tag = subprocess.run(
            ["git", "check-ref-format", "--allow-onelevel", f"refs/tags/{tag}"],
            cwd=str(ctx.workspace),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if check_tag.returncode != 0:
            return (
                f"OK: {commit_out}\nPUSH: {push_out}\n"
                f"TAG skipped: invalid tag '{tag}'"
            )

        tag_note = tag_message or message
        tag_result = subprocess.run(
            ["git", "tag", "-a", tag, "-m", tag_note],
            cwd=str(ctx.workspace),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if tag_result.returncode != 0:
            return (
                f"OK: {commit_out}\nPUSH: {push_out}\n"
                f"TAG failed: {(tag_result.stderr or tag_result.stdout or '').strip()}"
            )

        tag_push_result = subprocess.run(
            ["git", "push", "origin", f"refs/tags/{tag}"],
            cwd=str(ctx.workspace),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if tag_push_result.returncode != 0:
            return (
                f"OK: {commit_out}\nPUSH: {push_out}\n"
                f"TAG push failed: {(tag_push_result.stderr or tag_push_result.stdout or '').strip()}"
            )

        tag_push_out = (tag_push_result.stdout or tag_push_result.stderr or "").strip()
        return f"OK: {commit_out}\nPUSH: {push_out}\nTAG: {tag}\nTAG_PUSH: {tag_push_out}"
    except subprocess.TimeoutExpired:
        return "Error: tests timed out (180s)"
    except Exception as e:
        return f"Error: {e}"


def _ensure_git_identity(workspace: Path) -> None:
    name = subprocess.run(
        ["git", "config", "--get", "user.name"],
        cwd=str(workspace),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    email = subprocess.run(
        ["git", "config", "--get", "user.email"],
        cwd=str(workspace),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    if name.returncode != 0 or not (name.stdout or "").strip():
        subprocess.run(
            ["git", "config", "user.name", "Palimpsest Agent"],
            cwd=str(workspace),
            capture_output=True,
            check=True,
        )
    if email.returncode != 0 or not (email.stdout or "").strip():
        subprocess.run(
            ["git", "config", "user.email", "palimpsest-agent@local"],
            cwd=str(workspace),
            capture_output=True,
            check=True,
        )


# ── Registry ─────────────────────────────────────────────────────────────────

_ALL_TOOLS: list[Callable] = [
    read_file,
    write_file,
    list_files,
    shell,
    events_api,
    git_commit,
]


def build_tools(ctx: ToolContext) -> dict[str, ToolDef]:
    """Build the tool registry with context bound to each handler."""
    registry: dict[str, ToolDef] = {}
    for fn in _ALL_TOOLS:
        schema = _build_schema(fn)
        name = fn.__name__
        hints = {k: v for k, v in get_type_hints(fn).items() if k != "return"}

        def _make(f: Callable, h: dict) -> Callable[..., str]:
            def handler(**kwargs: Any) -> str:
                coerced = {k: _coerce(v, h[k]) if k in h else v for k, v in kwargs.items()}
                return f(ctx, **coerced)
            return handler

        registry[name] = ToolDef(name=name, schema=schema, handler=_make(fn, hints))
    return registry
