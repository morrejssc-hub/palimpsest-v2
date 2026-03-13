from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

from agent.config import Config
from agent import main as main_mod
from agent.main import _attempt_auto_wip_snapshot, _auto_wip_commit_and_push, _sanitize_git_ref_token, _single_line


def _init_repo_with_remote(base: Path) -> tuple[Path, Path]:
    repo = base / "repo"
    remote = base / "remote.git"
    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True, text=True)
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True, text=True)
    subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=str(repo), check=True, capture_output=True, text=True)
    return repo, remote


def test_auto_wip_commit_and_push_when_dirty(tmp_path: Path):
    repo, remote = _init_repo_with_remote(tmp_path)
    (repo / "dirty.txt").write_text("pending change\n", encoding="utf-8")

    cfg = Config(
        workspace_path=str(repo),
        generation=3,
        trigger_event_id="evt-1",
        agent_id="agent-gen3",
        turn_id="turn-42",
        job_id="job-42",
    )
    snapshot = _auto_wip_commit_and_push(cfg)
    assert snapshot is not None
    assert snapshot.mode == "auto_wip"
    assert snapshot.branch == "wip/gen-3/turn-turn-42"
    assert snapshot.generation == 3
    assert snapshot.turn_id == "turn-42"
    assert snapshot.job_id == "job-42"
    pushed_ref = subprocess.run(
        ["git", "--git-dir", str(remote), "show-ref", "--verify", "refs/heads/wip/gen-3/turn-turn-42"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert pushed_ref.returncode == 0


def test_auto_wip_noop_when_clean(tmp_path: Path):
    repo, _ = _init_repo_with_remote(tmp_path)

    cfg = Config(
        workspace_path=str(repo),
        generation=0,
        trigger_event_id="evt-1",
        agent_id="agent-gen0",
        turn_id="turn-1",
        job_id="job-1",
    )
    snapshot = _auto_wip_commit_and_push(cfg)
    assert snapshot is None


def test_auto_wip_sanitizes_branch_token_from_turn_id(tmp_path: Path):
    repo, remote = _init_repo_with_remote(tmp_path)
    (repo / "dirty.txt").write_text("pending change\n", encoding="utf-8")

    cfg = Config(
        workspace_path=str(repo),
        generation=1,
        trigger_event_id="evt-2",
        agent_id="agent-gen1",
        turn_id="../bad ref^name with spaces",
        job_id="job-2",
    )
    snapshot = _auto_wip_commit_and_push(cfg)

    assert snapshot is not None
    assert snapshot.branch == "wip/gen-1/turn-bad-ref-name-with-spaces"

    pushed_ref = subprocess.run(
        ["git", "--git-dir", str(remote), "show-ref", "--verify", "refs/heads/wip/gen-1/turn-bad-ref-name-with-spaces"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert pushed_ref.returncode == 0


def test_sanitize_git_ref_token_rewrites_lock_suffix():
    assert _sanitize_git_ref_token("turn.lock") == "turn-lock"
    assert _sanitize_git_ref_token("TURN.LOCK") == "TURN-lock"


def test_auto_wip_rewrites_lock_suffix_in_branch_token(tmp_path: Path):
    repo, remote = _init_repo_with_remote(tmp_path)
    (repo / "dirty.txt").write_text("pending change\n", encoding="utf-8")

    cfg = Config(
        workspace_path=str(repo),
        generation=6,
        trigger_event_id="evt-lock",
        agent_id="agent-gen6",
        turn_id="turn.lock",
        job_id="job-lock",
    )
    snapshot = _auto_wip_commit_and_push(cfg)

    assert snapshot is not None
    assert snapshot.branch == "wip/gen-6/turn-turn-lock"

    pushed_ref = subprocess.run(
        ["git", "--git-dir", str(remote), "show-ref", "--verify", "refs/heads/wip/gen-6/turn-turn-lock"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert pushed_ref.returncode == 0


def test_auto_wip_falls_back_to_job_id_when_turn_id_sanitizes_to_auto(tmp_path: Path):
    repo, remote = _init_repo_with_remote(tmp_path)
    (repo / "dirty.txt").write_text("pending change\n", encoding="utf-8")

    cfg = Config(
        workspace_path=str(repo),
        generation=4,
        trigger_event_id="evt-fallback-job",
        agent_id="agent-gen4",
        turn_id="...",  # sanitizes to fallback marker
        job_id="job-4",
    )
    snapshot = _auto_wip_commit_and_push(cfg)

    assert snapshot is not None
    assert snapshot.branch == "wip/gen-4/turn-job-4"

    commit = subprocess.run(
        ["git", "-C", str(repo), "log", "-1", "--pretty=%s"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert (commit.stdout or "").strip() == "wip: auto-save generation 4 turn ..."

    pushed_ref = subprocess.run(
        ["git", "--git-dir", str(remote), "show-ref", "--verify", "refs/heads/wip/gen-4/turn-job-4"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert pushed_ref.returncode == 0


def test_auto_wip_uses_timestamp_when_turn_and_job_sanitize_to_auto(tmp_path: Path):
    repo, remote = _init_repo_with_remote(tmp_path)
    (repo / "dirty.txt").write_text("pending change\n", encoding="utf-8")

    cfg = Config(
        workspace_path=str(repo),
        generation=5,
        trigger_event_id="evt-fallback-time",
        agent_id="agent-gen5",
        turn_id="...",
        job_id="...",
    )
    snapshot = _auto_wip_commit_and_push(cfg)

    assert snapshot is not None
    assert re.fullmatch(r"wip/gen-5/turn-\d+", snapshot.branch)

    commit = subprocess.run(
        ["git", "-C", str(repo), "log", "-1", "--pretty=%s"],
        check=True,
        capture_output=True,
        text=True,
    )
    subject = (commit.stdout or "").strip()
    assert re.fullmatch(r"wip: auto-save generation 5 turn \d+", subject)

    pushed_ref = subprocess.run(
        ["git", "--git-dir", str(remote), "show-ref", "--verify", f"refs/heads/{snapshot.branch}"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert pushed_ref.returncode == 0


def test_attempt_auto_wip_snapshot_reports_error_in_detail_without_raising(tmp_path: Path):
    # No remote configured -> push fails inside _auto_wip_commit_and_push.
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True, text=True)
    (repo / "dirty.txt").write_text("pending change\n", encoding="utf-8")

    cfg = Config(
        workspace_path=str(repo),
        generation=0,
        trigger_event_id="evt-err",
        agent_id="agent-gen0",
        turn_id="turn-err",
        job_id="job-err",
    )
    client = MagicMock()

    detail = _attempt_auto_wip_snapshot(client, cfg)

    assert detail.startswith("auto_wip_error=")
    # Even on failure, no snapshot event should be emitted.
    client.append.assert_not_called()


def test_auto_wip_noop_when_status_is_dirty_but_index_is_empty(monkeypatch):
    cfg = Config(
        workspace_path="/tmp/irrelevant",
        generation=0,
        trigger_event_id="evt-empty-index",
        agent_id="agent-gen0",
        turn_id="turn-empty-index",
        job_id="job-empty-index",
    )

    def fake_run_git(_workspace, args, check=True):
        cmd = tuple(args)
        if cmd == ("status", "--porcelain"):
            return subprocess.CompletedProcess(args, 0, stdout="M stale.tmp\n", stderr="")
        if cmd in {
            ("config", "--get", "user.name"),
            ("config", "--get", "user.email"),
        }:
            return subprocess.CompletedProcess(args, 0, stdout="agent\n", stderr="")
        if cmd == ("add", "-A"):
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if cmd == ("diff", "--cached", "--quiet"):
            # git returns 0 when no staged diff exists.
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if cmd == ("checkout", "-B", "wip/gen-0/turn-turn-empty-index"):
            raise AssertionError("checkout must not run when staged diff is empty")
        if cmd == ("commit", "-m", "wip: auto-save generation 0 turn turn-empty-index"):
            raise AssertionError("commit must not run when staged diff is empty")
        raise AssertionError(f"unexpected git command: {cmd!r}")

    monkeypatch.setattr(main_mod, "_run_git", fake_run_git)

    snapshot = _auto_wip_commit_and_push(cfg)

    assert snapshot is None


def test_attempt_auto_wip_snapshot_appends_saved_event_on_success(tmp_path: Path):
    repo, _ = _init_repo_with_remote(tmp_path)
    (repo / "dirty.txt").write_text("pending change\n", encoding="utf-8")

    cfg = Config(
        workspace_path=str(repo),
        generation=2,
        trigger_event_id="evt-ok",
        agent_id="agent-gen2",
        turn_id="turn-ok",
        job_id="job-ok",
    )
    client = MagicMock()

    detail = _attempt_auto_wip_snapshot(client, cfg)

    assert detail.startswith("auto_wip_branch=")
    assert " auto_wip_commit=" in detail
    client.append.assert_called_once()



def test_auto_wip_checks_out_branch_only_after_staged_diff_detected(monkeypatch, tmp_path: Path):
    (tmp_path / ".git").mkdir()

    cfg = Config(
        workspace_path=str(tmp_path),
        generation=0,
        trigger_event_id="evt-staged",
        agent_id="agent-gen0",
        turn_id="turn-staged",
        job_id="job-staged",
    )

    call_order: list[tuple[str, ...]] = []

    def fake_run_git(_workspace, args, check=True):
        cmd = tuple(args)
        call_order.append(cmd)
        if cmd == ("status", "--porcelain"):
            return subprocess.CompletedProcess(args, 0, stdout="M tracked.py\n", stderr="")
        if cmd in {
            ("config", "--get", "user.name"),
            ("config", "--get", "user.email"),
        }:
            return subprocess.CompletedProcess(args, 0, stdout="agent\n", stderr="")
        if cmd == ("add", "-A"):
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if cmd == ("diff", "--cached", "--quiet"):
            # git returns 1 when staged changes exist.
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="")
        if cmd == ("rev-parse", "--verify", "HEAD"):
            # No pre-existing commits -> nothing to restore.
            return subprocess.CompletedProcess(args, 128, stdout="", stderr="fatal: Needed a single revision")
        if cmd == ("checkout", "-B", "wip/gen-0/turn-turn-staged"):
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if cmd == ("commit", "-m", "wip: auto-save generation 0 turn turn-staged"):
            return subprocess.CompletedProcess(args, 0, stdout="[wip] commit\n", stderr="")
        if cmd == ("push", "-u", "origin", "wip/gen-0/turn-turn-staged"):
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if cmd == ("rev-parse", "HEAD"):
            return subprocess.CompletedProcess(args, 0, stdout="abc123\n", stderr="")
        raise AssertionError(f"unexpected git command: {cmd!r}")

    monkeypatch.setattr(main_mod, "_run_git", fake_run_git)

    snapshot = _auto_wip_commit_and_push(cfg)

    assert snapshot is not None
    assert snapshot.branch == "wip/gen-0/turn-turn-staged"
    assert call_order.index(("diff", "--cached", "--quiet")) < call_order.index(
        ("checkout", "-B", "wip/gen-0/turn-turn-staged")
    )



def test_attempt_auto_wip_snapshot_reports_append_failure_without_raising(tmp_path: Path):
    repo, _ = _init_repo_with_remote(tmp_path)
    (repo / "dirty.txt").write_text("pending change\n", encoding="utf-8")

    cfg = Config(
        workspace_path=str(repo),
        generation=2,
        trigger_event_id="evt-ok",
        agent_id="agent-gen2",
        turn_id="turn-ok",
        job_id="job-ok",
    )
    client = MagicMock()
    client.append.side_effect = RuntimeError("eventstore append down")

    detail = _attempt_auto_wip_snapshot(client, cfg)

    assert detail.startswith("auto_wip_branch=")
    assert " auto_wip_commit=" in detail
    assert " auto_wip_error=" in detail
    assert "eventstore append down" in detail



def test_single_line_survives_unstringifiable_values():
    class BadStr:
        def __str__(self):
            raise RuntimeError("cannot stringify")

    rendered = _single_line(BadStr())

    assert rendered == "<BadStr str-error: cannot stringify>"


def test_single_line_survives_unstringifiable_exception_from_bad_str():
    class BadExc(Exception):
        def __str__(self):
            raise RuntimeError("cannot stringify exception")

    class BadStrWithBadExc:
        def __str__(self):
            raise BadExc()

    rendered = _single_line(BadStrWithBadExc())

    assert rendered == "<BadStrWithBadExc str-error: BadExc>"


def test_auto_wip_restores_original_branch_after_snapshot(tmp_path: Path):
    repo, _ = _init_repo_with_remote(tmp_path)

    subprocess.run(["git", "config", "user.name", "agent"], cwd=str(repo), check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.email", "agent@example.com"], cwd=str(repo), check=True, capture_output=True, text=True)

    (repo / "seed.txt").write_text("seed\n", encoding="utf-8")
    subprocess.run(["git", "add", "seed.txt"], cwd=str(repo), check=True, capture_output=True, text=True)
    subprocess.run(["git", "commit", "-m", "seed"], cwd=str(repo), check=True, capture_output=True, text=True)

    subprocess.run(["git", "checkout", "-b", "feature/work"], cwd=str(repo), check=True, capture_output=True, text=True)
    (repo / "dirty.txt").write_text("pending change\n", encoding="utf-8")

    cfg = Config(
        workspace_path=str(repo),
        generation=7,
        trigger_event_id="evt-restore-branch",
        agent_id="agent-gen7",
        turn_id="turn-restore-branch",
        job_id="job-restore-branch",
    )

    snapshot = _auto_wip_commit_and_push(cfg)

    assert snapshot is not None

    current_branch = subprocess.run(
        ["git", "-C", str(repo), "branch", "--show-current"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert (current_branch.stdout or "").strip() == "feature/work"


def test_auto_wip_restores_detached_head_after_snapshot(tmp_path: Path):
    repo, _ = _init_repo_with_remote(tmp_path)

    subprocess.run(["git", "config", "user.name", "agent"], cwd=str(repo), check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.email", "agent@example.com"], cwd=str(repo), check=True, capture_output=True, text=True)

    (repo / "seed.txt").write_text("seed\n", encoding="utf-8")
    subprocess.run(["git", "add", "seed.txt"], cwd=str(repo), check=True, capture_output=True, text=True)
    subprocess.run(["git", "commit", "-m", "seed"], cwd=str(repo), check=True, capture_output=True, text=True)

    sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()

    subprocess.run(["git", "checkout", sha], cwd=str(repo), check=True, capture_output=True, text=True)
    (repo / "dirty.txt").write_text("pending change\n", encoding="utf-8")

    cfg = Config(
        workspace_path=str(repo),
        generation=8,
        trigger_event_id="evt-restore-detached",
        agent_id="agent-gen8",
        turn_id="turn-restore-detached",
        job_id="job-restore-detached",
    )

    snapshot = _auto_wip_commit_and_push(cfg)

    assert snapshot is not None

    restored_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert restored_sha == sha

    branch = subprocess.run(
        ["git", "-C", str(repo), "branch", "--show-current"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert branch == ""


def test_auto_wip_snapshot_succeeds_when_restore_checkout_fails(monkeypatch, tmp_path: Path):
    (tmp_path / ".git").mkdir()

    cfg = Config(
        workspace_path=str(tmp_path),
        generation=9,
        trigger_event_id="evt-restore-failure",
        agent_id="agent-gen9",
        turn_id="turn-restore-failure",
        job_id="job-restore-failure",
    )

    calls: list[tuple[tuple[str, ...], bool]] = []

    def fake_run_git(_workspace, args, check=True):
        cmd = tuple(args)
        calls.append((cmd, check))
        if cmd == ("status", "--porcelain"):
            return subprocess.CompletedProcess(args, 0, stdout="M tracked.py\n", stderr="")
        if cmd in {
            ("config", "--get", "user.name"),
            ("config", "--get", "user.email"),
        }:
            return subprocess.CompletedProcess(args, 0, stdout="agent\n", stderr="")
        if cmd == ("add", "-A"):
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if cmd == ("diff", "--cached", "--quiet"):
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="")
        if cmd == ("rev-parse", "--verify", "HEAD"):
            return subprocess.CompletedProcess(args, 0, stdout="seedsha\n", stderr="")
        if cmd == ("symbolic-ref", "--quiet", "--short", "HEAD"):
            return subprocess.CompletedProcess(args, 0, stdout="master\n", stderr="")
        if cmd == ("checkout", "-B", "wip/gen-9/turn-turn-restore-failure"):
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if cmd == ("commit", "-m", "wip: auto-save generation 9 turn turn-restore-failure"):
            return subprocess.CompletedProcess(args, 0, stdout="[wip] commit\n", stderr="")
        if cmd == ("push", "-u", "origin", "wip/gen-9/turn-turn-restore-failure"):
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if cmd == ("rev-parse", "HEAD"):
            return subprocess.CompletedProcess(args, 0, stdout="abc123\n", stderr="")
        if cmd == ("checkout", "master"):
            # Restore failure should not fail the snapshot flow.
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="restore failed")
        raise AssertionError(f"unexpected git command: {cmd!r}")

    monkeypatch.setattr(main_mod, "_run_git", fake_run_git)

    snapshot = _auto_wip_commit_and_push(cfg)

    assert snapshot is not None
    assert snapshot.branch == "wip/gen-9/turn-turn-restore-failure"
    assert snapshot.commit_sha == "abc123"
    assert (("checkout", "master"), False) in calls


def test_list_subscriptions_includes_supervisor_checkpoint(tmp_path: Path):
    repo_root = Path(__file__).resolve().parents[1]
    cmd = [
        sys.executable,
        "-m",
        "agent.main",
        "--list-subscriptions",
    ]
    proc = subprocess.run(
        cmd,
        cwd=str(repo_root),
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    subscriptions = json.loads((proc.stdout or "").strip())
    assert subscriptions == sorted(subscriptions)
    assert "supervisor_checkpoint" in subscriptions
    assert "supervisor_started" in subscriptions
    assert "generation_handoff" in subscriptions
    assert "commit_ci_result" in subscriptions
    assert "ci_result" in subscriptions
    assert "genesis" in subscriptions
    assert "*" in subscriptions
