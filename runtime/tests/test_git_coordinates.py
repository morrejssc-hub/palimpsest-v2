from __future__ import annotations

import subprocess
from pathlib import Path

from palimpsest_runtime.config import GitCoordinates, load_config
from palimpsest_runtime.git_ops import checkout_repo
from palimpsest_runtime.launcher import launch


def test_load_config_derives_write_flow_and_job_branch():
    config = load_config(
        repo_url="git@example.com:palimpsest-v2/agent.git",
        source_ref="main",
        target_ref="main",
        workspace_dir="/tmp/workspace",
        entry_command="echo ok",
        job_id="job-123",
    )

    assert config.coordinates.repo_url.endswith("/agent.git")
    assert config.coordinates.source_ref == "main"
    assert config.coordinates.target_ref == "main"
    assert config.coordinates.flow_type == "write"
    assert config.coordinates.job_branch == "job/job-123"


def test_load_config_derives_read_flow_when_target_ref_missing():
    config = load_config(
        repo_url="git@example.com:palimpsest-v2/supervisor.git",
        source_ref="main",
        target_ref="",
        workspace_dir="/tmp/workspace",
        entry_command="echo ok",
    )

    assert config.coordinates.flow_type == "read"
    assert config.coordinates.job_branch == ""


def test_checkout_repo_uses_source_ref(tmp_path: Path):
    remote = tmp_path / "remote.git"
    seed = tmp_path / "seed"
    checkout = tmp_path / "checkout"

    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True, text=True)
    subprocess.run(["git", "init", str(seed)], check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.name", "Runtime Tests"], cwd=str(seed), check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.email", "runtime-tests@example.com"], cwd=str(seed), check=True, capture_output=True, text=True)
    subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=str(seed), check=True, capture_output=True, text=True)

    (seed / "state.txt").write_text("main\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=str(seed), check=True, capture_output=True, text=True)
    subprocess.run(["git", "commit", "-m", "main"], cwd=str(seed), check=True, capture_output=True, text=True)
    subprocess.run(["git", "branch", "-M", "main"], cwd=str(seed), check=True, capture_output=True, text=True)
    subprocess.run(["git", "push", "-u", "origin", "main"], cwd=str(seed), check=True, capture_output=True, text=True)

    subprocess.run(["git", "checkout", "-b", "feature/x"], cwd=str(seed), check=True, capture_output=True, text=True)
    (seed / "state.txt").write_text("feature\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=str(seed), check=True, capture_output=True, text=True)
    subprocess.run(["git", "commit", "-m", "feature"], cwd=str(seed), check=True, capture_output=True, text=True)
    subprocess.run(["git", "push", "-u", "origin", "feature/x"], cwd=str(seed), check=True, capture_output=True, text=True)

    workspace = checkout_repo(
        repo_url=str(remote),
        workspace_dir=str(checkout),
        source_ref="feature/x",
    )

    assert workspace == checkout
    assert (checkout / "state.txt").read_text(encoding="utf-8") == "feature\n"


def test_launch_injects_git_environment(monkeypatch, tmp_path: Path):
    captured: dict[str, str] = {}

    def _fake_run(command, cwd, env, shell):  # noqa: ANN001
        captured["GIT_REPO_URL"] = env.get("GIT_REPO_URL", "")
        captured["GIT_SOURCE_REF"] = env.get("GIT_SOURCE_REF", "")
        captured["GIT_TARGET_REF"] = env.get("GIT_TARGET_REF", "")
        captured["GIT_FLOW_TYPE"] = env.get("GIT_FLOW_TYPE", "")
        captured["GIT_JOB_BRANCH"] = env.get("GIT_JOB_BRANCH", "")

        class _Completed:
            returncode = 0

        return _Completed()

    monkeypatch.setattr("palimpsest_runtime.launcher.subprocess.run", _fake_run)

    coordinates = GitCoordinates(
        repo_url="git@example.com:palimpsest-v2/agent.git",
        source_ref="main",
        target_ref="main",
        job_id="job-321",
    )
    launch("echo ok", tmp_path, coordinates=coordinates)

    assert captured["GIT_REPO_URL"].endswith("/agent.git")
    assert captured["GIT_SOURCE_REF"] == "main"
    assert captured["GIT_TARGET_REF"] == "main"
    assert captured["GIT_FLOW_TYPE"] == "write"
    assert captured["GIT_JOB_BRANCH"] == "job/job-321"
