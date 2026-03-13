"""Agent entry point.

Usage (called by Supervisor when creating a k8s Job):
    python -m agent.main \
        --trigger-event-id <uuid> \
        --agent-id agent-gen<N> \
        --generation <N> \
        --turn-id <turn-id> \
        --job-id <job-id>

Supervisor discovery:
    python -m agent.main --list-subscriptions
    # outputs: ["genesis", "commit_ci_result", "tag_ci_result", "generation_handoff", ...]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from palimpsest_contracts.events import BRANCH_ABANDONED, BRANCH_MERGED, GIT_WORKSPACE_READY, WORKSPACE_SNAPSHOT_SAVED
from palimpsest_contracts.models import BranchAbandonedData, BranchMergedData, GitWorkspaceReadyData, WorkspaceSnapshotSavedData

from .config import load_config
from .events import EventStoreClient, EventStoreError
from .lifecycle import AgentLifecycle


def _run_git(workspace: Path, args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["git", *args],
        cwd=str(workspace),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if check and result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "git command failed").strip())
    return result


def _ensure_git_identity(workspace: Path) -> None:
    name = _run_git(workspace, ["config", "--get", "user.name"], check=False)
    email = _run_git(workspace, ["config", "--get", "user.email"], check=False)
    if name.returncode != 0 or not (name.stdout or "").strip():
        _run_git(workspace, ["config", "user.name", "Palimpsest Agent"])
    if email.returncode != 0 or not (email.stdout or "").strip():
        _run_git(workspace, ["config", "user.email", "palimpsest-agent@local"])


def _sanitize_git_ref_token(value: str) -> str:
    """Return a conservative git-ref-safe token for branch suffixes."""
    # Keep simple ASCII ref-safe characters only; separator chars collapse to '-'.
    token = re.sub(r"[^A-Za-z0-9._-]+", "-", value)
    token = re.sub(r"[-._]{2,}", "-", token)

    # Git rejects ref components ending in `.lock`; normalize such suffixes so
    # auto-wip branch creation remains robust for unlucky turn/job identifiers.
    if token.lower().endswith(".lock"):
        token = token[:-5] + "-lock"

    return token.strip("-._") or "auto"


def _current_checkout_target(workspace: Path) -> str | None:
    """Best-effort checkout target to restore the pre-snapshot HEAD state.

    Returns a branch name when on a normal branch with commits, the current commit
    SHA when detached, or None for unborn HEAD states that cannot be restored via
    checkout (e.g., brand new repos with no commits).
    """
    head_sha = _run_git(workspace, ["rev-parse", "--verify", "HEAD"], check=False)
    if head_sha.returncode != 0 or not (head_sha.stdout or "").strip():
        return None

    symbolic = _run_git(workspace, ["symbolic-ref", "--quiet", "--short", "HEAD"], check=False)
    if symbolic.returncode == 0 and (symbolic.stdout or "").strip():
        return (symbolic.stdout or "").strip()

    return (head_sha.stdout or "").strip()


def _auto_wip_commit_and_push(config) -> WorkspaceSnapshotSavedData | None:
    workspace = Path(config.workspace_path)
    if not workspace.exists() or not (workspace / ".git").exists():
        return None

    status = _run_git(workspace, ["status", "--porcelain"], check=False)
    if status.returncode != 0:
        raise RuntimeError((status.stderr or status.stdout or "git status failed").strip())
    if not (status.stdout or "").strip():
        return None

    display_token = config.turn_id or config.job_id
    token = display_token or str(int(time.time()))
    safe_token = _sanitize_git_ref_token(token)

    # If the selected token sanitizes to an empty/default marker (e.g. whitespace),
    # fall back to job_id and then to a timestamp so branch names remain useful/unique.
    if safe_token == "auto":
        job_token = _sanitize_git_ref_token(config.job_id or "")
        if job_token != "auto":
            safe_token = job_token
            if not display_token:
                display_token = config.job_id
        else:
            safe_token = str(int(time.time()))
            # Both turn_id and job_id were effectively unusable for refs.
            # Use the timestamp token in commit detail for traceability.
            display_token = safe_token

    branch = f"wip/gen-{config.generation}/turn-{safe_token}"
    message = f"wip: auto-save generation {config.generation} turn {display_token or safe_token}"

    _ensure_git_identity(workspace)
    _run_git(workspace, ["add", "-A"])

    # A pre-add dirty status can still end up with no staged diff (e.g. transient
    # worktree noise resolved before commit). Treat as no-op instead of surfacing a
    # misleading auto_wip_error from `git commit`.
    staged_quiet = _run_git(workspace, ["diff", "--cached", "--quiet"], check=False)
    if staged_quiet.returncode == 0:
        return None
    if staged_quiet.returncode != 1:
        raise RuntimeError((staged_quiet.stderr or staged_quiet.stdout or "git diff --cached failed").strip())

    # Only switch/create the auto-WIP branch when there is a real staged diff.
    # This avoids leaving behind empty branch switches on no-op snapshot attempts.
    restore_target = _current_checkout_target(workspace)

    _run_git(workspace, ["checkout", "-B", branch])
    try:
        _run_git(workspace, ["commit", "-m", message])
        _run_git(workspace, ["push", "-u", "origin", branch])
        sha = (_run_git(workspace, ["rev-parse", "HEAD"]).stdout or "").strip()
    finally:
        if restore_target:
            # Preserve durable snapshot progress (commit+push) even if restoring the
            # prior checkout target fails for environment-specific reasons.
            _run_git(workspace, ["checkout", restore_target], check=False)

    return WorkspaceSnapshotSavedData(
        mode="auto_wip",
        branch=branch,
        commit_sha=sha,
        generation=config.generation,
        turn_id=config.turn_id,
        job_id=config.job_id,
    )


def _single_line(text: object, *, max_len: int = 300) -> str:
    try:
        raw = str(text)
    except Exception as exc:  # defensive: hostile/custom __str__
        try:
            exc_text = str(exc)
        except Exception:
            exc_text = type(exc).__name__
        raw = f"<{type(text).__name__} str-error: {exc_text}>"

    value = " ".join(raw.split())
    if len(value) > max_len:
        return value[: max_len - 3] + "..."
    return value


def _normalize_final_output(text: object, *, max_len: int = 12000) -> str:
    try:
        raw = str(text)
    except Exception as exc:
        return f"<final_output_error: {_single_line(exc, max_len=200)}>"
    normalized = raw.strip()
    if len(normalized) <= max_len:
        return normalized
    return normalized[: max_len - 3] + "..."


def _attempt_auto_wip_snapshot(client: EventStoreClient, config) -> str:
    """Best-effort auto-WIP checkpoint that never raises to caller.

    Returns a detail suffix for JOB_SUCCEEDED when an auto-WIP snapshot was saved
    or when snapshotting failed.
    """
    try:
        snapshot = _auto_wip_commit_and_push(config)
    except Exception as exc:
        return f"auto_wip_error={_single_line(exc)}"

    if not snapshot:
        return ""

    snapshot_detail = f"auto_wip_branch={snapshot.branch} auto_wip_commit={snapshot.commit_sha}"

    try:
        client.append(WORKSPACE_SNAPSHOT_SAVED, snapshot.model_dump())
    except Exception as exc:
        # Commit+push already succeeded; retain branch/commit for recoverability even
        # when EventStore append is temporarily unavailable.
        return f"{snapshot_detail} auto_wip_error={_single_line(exc)}"

    return snapshot_detail


def _workdir_anchor(workspace_path: str) -> tuple[str, str]:
    workspace = Path(workspace_path)
    if not workspace.exists() or not (workspace / ".git").exists():
        return "", ""

    workspace_ref = _current_checkout_target(workspace) or ""
    head = _run_git(workspace, ["rev-parse", "--verify", "HEAD"], check=False)
    commit_sha = (head.stdout or "").strip() if head.returncode == 0 else ""
    return workspace_ref, commit_sha


def _workdir_finalize_metadata(config, explicit_commit_pushed: bool, success_detail: str) -> tuple[str, str, str]:
    workspace = Path(config.workspace_path)
    branch = _current_checkout_target(workspace) or ""
    head = _run_git(workspace, ["rev-parse", "HEAD"], check=False)
    commit_sha = (head.stdout or "").strip() if head.returncode == 0 else ""

    if explicit_commit_pushed:
        return "committed", branch, commit_sha

    if success_detail.startswith("auto_wip_branch="):
        branch_token, _, remainder = success_detail.partition(" auto_wip_commit=")
        branch = branch_token.split("=", 1)[1]
        commit_sha = remainder.split(" ", 1)[0] if remainder else commit_sha
        return "wip", branch, commit_sha

    if workspace.exists() and (workspace / ".git").exists():
        status = _run_git(workspace, ["status", "--porcelain"], check=False)
        if (status.stdout or "").strip():
            return "wip", branch, commit_sha

    return "no_change", branch, commit_sha


def _is_write_flow(config) -> bool:
    explicit = (config.git_flow_type or "").strip().lower()
    if explicit in {"write", "read"}:
        return explicit == "write"
    return bool((config.git_target_ref or "").strip())


def _resolved_job_branch(config) -> str:
    configured = (config.git_job_branch or "").strip()
    if configured:
        return configured
    if config.job_id:
        return f"job/{config.job_id}"
    return ""


def _git_coordinates(config) -> dict[str, str] | None:
    repo_url = (config.git_repo_url or "").strip()
    source_ref = (config.git_source_ref or "").strip()
    target_ref = (config.git_target_ref or "").strip()
    if not (repo_url or source_ref or target_ref):
        return None
    coordinates = {
        "repo_url": repo_url,
        "source_ref": source_ref,
    }
    if target_ref:
        coordinates["target_ref"] = target_ref
    return coordinates


def _prepare_write_workspace(config) -> None:
    workspace = Path(config.workspace_path)
    if not workspace.exists() or not (workspace / ".git").exists():
        return
    branch = _resolved_job_branch(config)
    if not branch:
        return
    _run_git(workspace, ["checkout", "-B", branch])
    _run_git(workspace, ["push", "-u", "origin", branch], check=False)


def _emit_git_workspace_ready(client: EventStoreClient, config, base_sha: str) -> None:
    payload = GitWorkspaceReadyData(
        repo_url=config.git_repo_url,
        source_ref=config.git_source_ref,
        target_ref=config.git_target_ref or None,
        job_branch=_resolved_job_branch(config),
        base_sha=base_sha,
        read_only=not _is_write_flow(config),
    )
    client.append(GIT_WORKSPACE_READY, payload.model_dump())


def _merge_write_workspace_and_emit(client: EventStoreClient, config) -> dict[str, str]:
    workspace = Path(config.workspace_path)
    target_ref = (config.git_target_ref or "").strip()
    if not target_ref:
        return {}

    job_branch = _resolved_job_branch(config)
    if job_branch:
        _run_git(workspace, ["checkout", job_branch], check=False)
    checkout_target = _run_git(workspace, ["checkout", target_ref], check=False)
    if checkout_target.returncode != 0:
        _run_git(workspace, ["fetch", "origin", target_ref], check=False)
        _run_git(workspace, ["checkout", "-B", target_ref, f"origin/{target_ref}"], check=False)
        _run_git(workspace, ["checkout", target_ref], check=True)
    if job_branch:
        _run_git(workspace, ["merge", "--ff-only", job_branch])
    _run_git(workspace, ["push", "origin", target_ref])

    target_head = _run_git(workspace, ["rev-parse", "HEAD"], check=False)
    target_ref_sha = (target_head.stdout or "").strip() if target_head.returncode == 0 else ""
    job_head = _run_git(workspace, ["rev-parse", job_branch], check=False) if job_branch else target_head
    last_commit_sha = (job_head.stdout or "").strip() if job_head.returncode == 0 else target_ref_sha

    client.append(
        BRANCH_MERGED,
        BranchMergedData(
            job_branch=job_branch,
            target_ref=target_ref,
            target_ref_sha=target_ref_sha,
        ).model_dump(),
    )
    if job_branch:
        _run_git(workspace, ["push", "origin", "--delete", job_branch], check=False)

    return {
        "job_branch": job_branch,
        "last_commit_sha": last_commit_sha,
        "target_ref_sha": target_ref_sha,
    }


def _branch_git_state(config) -> dict[str, str]:
    workspace = Path(config.workspace_path)
    job_branch = _resolved_job_branch(config)
    sha = ""
    if workspace.exists() and (workspace / ".git").exists():
        if job_branch:
            state_sha = _run_git(workspace, ["rev-parse", job_branch], check=False)
            if state_sha.returncode == 0:
                sha = (state_sha.stdout or "").strip()
        if not sha:
            head = _run_git(workspace, ["rev-parse", "HEAD"], check=False)
            if head.returncode == 0:
                sha = (head.stdout or "").strip()
    return {
        "job_branch": job_branch,
        "last_pushed_sha": sha,
    }


def _emit_branch_abandoned(client: EventStoreClient, config, reason: str) -> dict[str, str]:
    state = _branch_git_state(config)
    client.append(
        BRANCH_ABANDONED,
        BranchAbandonedData(
            job_branch=state.get("job_branch", ""),
            last_pushed_sha=state.get("last_pushed_sha", ""),
            reason=reason,
        ).model_dump(),
    )
    return state


def cli():
    parser = argparse.ArgumentParser(description="Palimpsest V2 Agent")
    parser.add_argument("--trigger-event-id", help="ID of the triggering event")
    parser.add_argument("--agent-id", default="agent-gen0", help="Agent source ID (e.g. agent-gen0)")
    parser.add_argument("--generation", type=int, default=0, help="Generation number")
    parser.add_argument("--turn-id", default="", help="Supervisor-assigned turn id")
    parser.add_argument("--job-id", default="", help="Executor job id")
    parser.add_argument(
        "--list-subscriptions",
        action="store_true",
        help="Print the event types this agent handles as JSON and exit",
    )
    args = parser.parse_args()

    if args.list_subscriptions:
        from .handlers import load_builtin_handlers
        from . import router

        load_builtin_handlers()
        print(json.dumps(router.registered_types()))
        return

    if not args.trigger_event_id:
        parser.error("--trigger-event-id is required unless --list-subscriptions is set")

    config = load_config(
        agent_id=args.agent_id,
        generation=args.generation,
        trigger_event_id=args.trigger_event_id,
        turn_id=args.turn_id,
        job_id=args.job_id,
    )

    from .handlers import load_builtin_handlers
    from . import router

    load_builtin_handlers()

    client = EventStoreClient(
        base_url=config.eventstore_url,
        agent_id=config.agent_id,
    )
    lifecycle = None

    try:
        client.register_source(kind="agent", metadata={"generation": config.generation})
        if _is_write_flow(config):
            _prepare_write_workspace(config)
        workspace_ref, workspace_commit_sha = _workdir_anchor(config.workspace_path)
        git_coordinates = _git_coordinates(config)
        lifecycle = AgentLifecycle(
            client=client,
            generation=config.generation,
            agent_id=config.agent_id,
            trigger_event_id=config.trigger_event_id,
            turn_id=config.turn_id,
            job_id=config.job_id,
            workspace_ref=workspace_ref,
            workspace_commit_sha=workspace_commit_sha,
            git_coordinates=git_coordinates,
            flow_type="write" if _is_write_flow(config) else "read",
        )
        lifecycle.begin_context_build()
        _emit_git_workspace_ready(client, config, workspace_commit_sha)

        trigger = client.get_event(config.trigger_event_id)
        handler = router.resolve(trigger)
        lifecycle.begin_executing()
        result = handler.execute(config, client, trigger)
        lifecycle.begin_workspace_commit()

        explicit_commit_pushed = bool(getattr(result, "explicit_commit_pushed", False))
        final_output = _normalize_final_output(getattr(result, "final_output", ""))
        git_result = None
        success_detail = ""
        if _is_write_flow(config):
            git_result = _merge_write_workspace_and_emit(client, config)
            target_ref = (config.git_target_ref or "").strip()
            success_detail = f"merged {_resolved_job_branch(config)} -> {target_ref}" if target_ref else "write_flow"
            outcome = "committed"
            branch = target_ref
            commit_sha = git_result.get("target_ref_sha", "")
        else:
            if not explicit_commit_pushed:
                success_detail = _attempt_auto_wip_snapshot(client, config)
            outcome, branch, commit_sha = _workdir_finalize_metadata(config, explicit_commit_pushed, success_detail)
        lifecycle.succeed(
            final_output=final_output,
            detail=success_detail,
            outcome=outcome,
            branch=branch,
            commit_sha=commit_sha,
            git_result=git_result,
        )
    except EventStoreError as e:
        try:
            git_state = None
            if _is_write_flow(config):
                try:
                    git_state = _emit_branch_abandoned(client, config, _single_line(e))
                except Exception:
                    git_state = _branch_git_state(config)
            if lifecycle is not None:
                lifecycle.fail(
                    e,
                    detail=_single_line(e),
                    final_output=_single_line(e, max_len=12000),
                    git_state=git_state,
                )
        except Exception:
            pass
        print(f"[agent] EventStore error: {_single_line(e)}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("[agent] Interrupted", file=sys.stderr)
        sys.exit(0)
    except Exception as e:
        try:
            git_state = None
            if _is_write_flow(config):
                try:
                    git_state = _emit_branch_abandoned(client, config, _single_line(e))
                except Exception:
                    git_state = _branch_git_state(config)
            if lifecycle is not None:
                lifecycle.fail(
                    e,
                    detail=_single_line(e),
                    final_output=_single_line(e, max_len=12000),
                    git_state=git_state,
                )
        except Exception:
            pass
        print(f"[agent] Error: {_single_line(e)}", file=sys.stderr)
        sys.exit(1)
    finally:
        client.close()


if __name__ == "__main__":
    cli()
