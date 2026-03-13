from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

from agent.kernel import KernelObservation, KernelRunSpec, KernelRunner
from agent.llm import LLMResponse
from agent.tools import ToolDef


def _tool(name: str, result: str = "ok") -> ToolDef:
    return ToolDef(
        name=name,
        schema={
            "type": "function",
            "function": {"name": name, "description": "", "parameters": {"type": "object", "properties": {}}},
        },
        handler=lambda **_kwargs: result,
    )


def _llm_response(content: str = "", tool_calls: list[Any] | None = None) -> LLMResponse:
    return LLMResponse(
        content=content,
        tool_calls=tool_calls or [],
        model="test-model",
        prompt_tokens=10,
        completion_tokens=5,
        total_tokens=15,
        latency_ms=100,
    )


def test_kernel_runner_returns_final_output_without_tool_calls():
    llm = MagicMock()
    llm.chat.return_value = _llm_response(content="done")
    observations: list[KernelObservation] = []

    runner = KernelRunner(
        llm=llm,
        tools={},
        on_observation=observations.append,
    )
    result = runner.run(
        KernelRunSpec(
            run_id="run-1",
            system_prompt="system",
            context_messages=[{"role": "user", "content": "hello"}],
            tools=[],
            model_config={"model": "test-model"},
            limits={"max_turns": 5},
        )
    )

    assert result.final_output == "done"
    assert result.stop_reason == "completed"
    assert any(obs.name == "run_started" for obs in observations)
    assert any(obs.name == "assistant_finished" for obs in observations)
    assert any(obs.name == "run_finished" for obs in observations)


def test_kernel_runner_executes_tool_calls_and_records_summary():
    from agent.llm import ToolCall

    llm = MagicMock()
    llm.chat.side_effect = [
        _llm_response(tool_calls=[ToolCall(id="tc-1", name="echo_tool", args={"value": "x"})]),
        _llm_response(content="all good"),
    ]
    observations: list[KernelObservation] = []
    runner = KernelRunner(
        llm=llm,
        tools={"echo_tool": _tool("echo_tool", "tool-ok")},
        on_observation=observations.append,
    )

    result = runner.run(
        KernelRunSpec(
            run_id="run-2",
            system_prompt="system",
            context_messages=[{"role": "user", "content": "go"}],
            tools=["echo_tool"],
            model_config={"model": "test-model"},
            limits={"max_turns": 5},
        )
    )

    assert result.final_output == "all good"
    assert result.tool_summary["calls"] == 1
    assert result.tool_summary["errors"] == 0
    assert any(obs.name == "tool_started" for obs in observations)
    assert any(obs.name == "tool_finished" for obs in observations)
