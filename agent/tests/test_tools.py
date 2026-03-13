"""Tests for tools.py"""
from __future__ import annotations
import tempfile
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from agent.tools import ToolContext, build_tools


def make_ctx(tmp_path: Path) -> ToolContext:
    return ToolContext(
        workspace=tmp_path,
        eventstore_url="http://localhost:8000",
        agent_id="agent-test",
        shell_timeout=5,
    )


def test_read_file_basic(tmp_path):
    (tmp_path / "hello.txt").write_text("hello world")
    ctx = make_ctx(tmp_path)
    tools = build_tools(ctx)
    result = tools["read_file"].handler(path="hello.txt")
    assert result == "hello world"


def test_read_file_line_numbers(tmp_path):
    (tmp_path / "f.txt").write_text("a\nb\nc")
    ctx = make_ctx(tmp_path)
    tools = build_tools(ctx)
    result = tools["read_file"].handler(path="f.txt", line_numbers=True)
    assert "1| a" in result
    assert "3| c" in result


def test_read_file_missing(tmp_path):
    ctx = make_ctx(tmp_path)
    tools = build_tools(ctx)
    result = tools["read_file"].handler(path="does_not_exist.txt")
    assert result.startswith("Error:")


def test_read_file_path_traversal(tmp_path):
    ctx = make_ctx(tmp_path)
    tools = build_tools(ctx)
    result = tools["read_file"].handler(path="../../etc/passwd")
    assert result.startswith("Error:")


def test_write_file_create(tmp_path):
    ctx = make_ctx(tmp_path)
    tools = build_tools(ctx)
    result = tools["write_file"].handler(path="new/file.txt", content="data")
    assert result.startswith("OK:")
    assert (tmp_path / "new" / "file.txt").read_text() == "data"


def test_write_file_patch_mode(tmp_path):
    f = tmp_path / "code.py"
    f.write_text("x = 1\ny = 2")
    ctx = make_ctx(tmp_path)
    tools = build_tools(ctx)
    result = tools["write_file"].handler(path="code.py", content="", search="y = 2", replace="y = 99")
    assert result.startswith("OK:")
    assert f.read_text() == "x = 1\ny = 99"


def test_write_file_patch_not_found(tmp_path):
    f = tmp_path / "f.py"
    f.write_text("hello")
    ctx = make_ctx(tmp_path)
    tools = build_tools(ctx)
    result = tools["write_file"].handler(path="f.py", content="", search="not_there", replace="x")
    assert result.startswith("Error:")


def test_write_file_path_traversal(tmp_path):
    ctx = make_ctx(tmp_path)
    tools = build_tools(ctx)
    result = tools["write_file"].handler(path="../outside.txt", content="bad")
    assert result.startswith("Error:")


def test_shell_basic(tmp_path):
    ctx = make_ctx(tmp_path)
    tools = build_tools(ctx)
    result = tools["shell"].handler(command="echo hello")
    assert "hello" in result


def test_shell_timeout(tmp_path):
    ctx = make_ctx(tmp_path)
    tools = build_tools(ctx)
    result = tools["shell"].handler(command=f'"{sys.executable}" -c "import time; time.sleep(60)"', timeout=1)
    assert "timed out" in result.lower() or "error" in result.lower()


def test_schema_generation():
    """Tool schemas should be valid OpenAI function schemas."""
    ctx = ToolContext(workspace=Path("/tmp"), eventstore_url="", agent_id="test")
    tools = build_tools(ctx)
    for name, tool in tools.items():
        schema = tool.schema
        assert schema["type"] == "function"
        assert "function" in schema
        fn = schema["function"]
        assert "name" in fn
        assert "description" in fn
        assert "parameters" in fn


def test_git_commit_also_pushes(tmp_path):
    repo = tmp_path / "repo"
    remote = tmp_path / "remote.git"

    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True, text=True)
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True, text=True)
    subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=str(repo), check=True, capture_output=True, text=True)

    (repo / "test_smoke.py").write_text("def test_smoke():\n    assert True\n", encoding="utf-8")
    (repo / "state.txt").write_text("v1\n", encoding="utf-8")

    ctx = make_ctx(repo)
    tools = build_tools(ctx)
    result = tools["git_commit"].handler(message="chore: durable checkpoint", branch="wip/test-commit-push")

    assert result.startswith("OK:")
    assert "PUSH:" in result
    assert ctx.explicit_commit_pushed is True

    pushed_ref = subprocess.run(
        ["git", "--git-dir", str(remote), "show-ref", "--verify", "refs/heads/wip/test-commit-push"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert pushed_ref.returncode == 0


def test_git_commit_with_tag_also_pushes_tag(tmp_path):
    repo = tmp_path / "repo"
    remote = tmp_path / "remote.git"

    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True, text=True)
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True, text=True)
    subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=str(repo), check=True, capture_output=True, text=True)

    (repo / "test_smoke.py").write_text("def test_smoke():\n    assert True\n", encoding="utf-8")
    (repo / "state.txt").write_text("v1\n", encoding="utf-8")

    ctx = make_ctx(repo)
    tools = build_tools(ctx)
    result = tools["git_commit"].handler(
        message="chore: tagged checkpoint",
        branch="wip/test-tag-push",
        tag="gen-0-anchor",
        tag_message="generation 0 anchor",
    )

    assert result.startswith("OK:")
    assert "PUSH:" in result
    assert "TAG: gen-0-anchor" in result
    assert "TAG_PUSH:" in result
    assert ctx.explicit_commit_pushed is True

    pushed_branch = subprocess.run(
        ["git", "--git-dir", str(remote), "show-ref", "--verify", "refs/heads/wip/test-tag-push"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert pushed_branch.returncode == 0

    pushed_tag = subprocess.run(
        ["git", "--git-dir", str(remote), "show-ref", "--verify", "refs/tags/gen-0-anchor"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert pushed_tag.returncode == 0


def test_git_commit_emits_git_checkpoint_when_event_client_is_configured(tmp_path):
    repo = tmp_path / "repo"
    remote = tmp_path / "remote.git"

    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True, text=True)
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True, text=True)
    subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=str(repo), check=True, capture_output=True, text=True)

    (repo / "test_smoke.py").write_text("def test_smoke():\n    assert True\n", encoding="utf-8")
    (repo / "state.txt").write_text("v1\n", encoding="utf-8")

    event_client = MagicMock()
    ctx = ToolContext(
        workspace=repo,
        eventstore_url="http://localhost:8000",
        agent_id="agent-test",
        shell_timeout=5,
        event_client=event_client,
        job_id="job-777",
        target_ref="task/777",
    )
    tools = build_tools(ctx)

    result = tools["git_commit"].handler(message="chore: checkpoint", branch="job/job-777")

    assert result.startswith("OK:")
    checkpoint_calls = [call for call in event_client.append.call_args_list if call.args[0] == "git_checkpoint"]
    assert len(checkpoint_calls) == 1
    payload = checkpoint_calls[0].args[1]
    assert payload["job_id"] == "job-777"
    assert payload["job_branch"] == "job/job-777"
    assert payload["target_ref"] == "task/777"
    assert payload["commit_sha"] != ""
