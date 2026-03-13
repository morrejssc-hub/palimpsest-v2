"""Tests for loop.py and router.py"""
from __future__ import annotations
from unittest.mock import MagicMock, patch
from pathlib import Path

import pytest

from agent.loop import run
from agent.llm import LLMResponse, ToolCall
from agent.tools import ToolContext, build_tools, ToolDef


def make_tool(name: str, return_val: str = "ok") -> ToolDef:
    return ToolDef(
        name=name,
        schema={"type": "function", "function": {"name": name, "description": "", "parameters": {"type": "object", "properties": {}}}},
        handler=lambda **kw: return_val,
    )


def make_llm_response(content: str = "", tool_calls=None) -> LLMResponse:
    return LLMResponse(
        content=content,
        tool_calls=tool_calls or [],
        model="test-model",
        prompt_tokens=10,
        completion_tokens=5,
        total_tokens=15,
        latency_ms=100,
    )


def make_client():
    client = MagicMock()
    client.append = MagicMock()
    return client


def test_loop_no_tools(tmp_path):
    """Loop exits immediately when LLM returns no tool calls."""
    llm = MagicMock()
    llm.chat.return_value = make_llm_response(content="Done!")
    client = make_client()

    result = run(
        system_prompt="You are helpful.",
        messages=[{"role": "user", "content": "hello"}],
        tools={},
        llm=llm,
        client=client,
        max_turns=5,
    )

    assert result == "Done!"
    assert llm.chat.call_count == 1
    event_types = [call.args[0] for call in client.append.call_args_list]
    assert "agent_start" not in event_types
    assert "agent_end" not in event_types
    assert "turn_start" in event_types
    assert "turn_end" in event_types
    assert "llm_request" in event_types
    assert "llm_response" in event_types

    llm_response_calls = [call for call in client.append.call_args_list if call.args[0] == "llm_response"]
    assert llm_response_calls[0].args[1]["content_preview"] == "Done!"
    assert llm_response_calls[0].args[1]["turn"] == 0


def test_loop_with_tool_call(tmp_path):
    """Loop executes tool call and then gets final response."""
    llm = MagicMock()
    llm.chat.side_effect = [
        # First call: tool call
        make_llm_response(tool_calls=[ToolCall(id="tc1", name="my_tool", args={"x": "1"})]),
        # Second call: final response
        make_llm_response(content="All done."),
    ]
    client = make_client()
    tools = {"my_tool": make_tool("my_tool", "tool result")}

    result = run(
        system_prompt="sys",
        messages=[{"role": "user", "content": "go"}],
        tools=tools,
        llm=llm,
        client=client,
        max_turns=5,
    )

    assert result == "All done."
    assert llm.chat.call_count == 2
    event_types = [call.args[0] for call in client.append.call_args_list]
    assert "tool_exec" in event_types
    assert "tool_result" in event_types


def test_loop_max_turns():
    """Loop stops at max_turns."""
    llm = MagicMock()
    # Always return a tool call — should hit max_turns
    llm.chat.return_value = make_llm_response(
        tool_calls=[ToolCall(id="tc1", name="my_tool", args={})]
    )
    client = make_client()
    tools = {"my_tool": make_tool("my_tool")}

    run(
        system_prompt="sys",
        messages=[{"role": "user", "content": "go"}],
        tools=tools,
        llm=llm,
        client=client,
        max_turns=3,
    )

    assert llm.chat.call_count == 3
    event_types = [call.args[0] for call in client.append.call_args_list]
    assert "max_turns_reached" in event_types


def test_router_dispatch():
    """Router resolves correct handler for registered event types."""
    from agent.router import resolve, _REGISTRY
    from agent.events import Event

    # Ensure handlers are registered by importing them
    import agent.handlers.genesis
    import agent.handlers.ci_result
    import agent.handlers.handoff
    import agent.handlers.default

    trigger = Event(id="1", source_id="test", type="genesis", ts="2024-01-01T00:00:00", data={})
    handler = resolve(trigger)
    from agent.handlers.genesis import GenesisHandler
    assert isinstance(handler, GenesisHandler)


def test_router_fallback():
    """Router falls back to DefaultHandler for unknown event types."""
    import agent.handlers.default  # ensure registered
    from agent.router import resolve
    from agent.events import Event

    trigger = Event(id="2", source_id="test", type="unknown_xyz", ts="2024-01-01T00:00:00", data={})
    handler = resolve(trigger)
    from agent.handlers.default import DefaultHandler
    assert isinstance(handler, DefaultHandler)


def test_router_supervisor_checkpoint_dispatch():
    """Router resolves SupervisorCheckpointHandler for continuation wakeups."""
    import agent.handlers.default  # ensure fallback registration exists
    import agent.handlers.supervisor_checkpoint
    from agent.router import resolve
    from agent.events import Event
    from agent.handlers.supervisor_checkpoint import SupervisorCheckpointHandler

    trigger = Event(
        id="3",
        source_id="test",
        type="supervisor_checkpoint",
        ts="2024-01-01T00:00:00",
        data={"action": "continue_dispatch"},
    )
    handler = resolve(trigger)
    assert isinstance(handler, SupervisorCheckpointHandler)


def test_register_rejects_blank_event_type():
    from agent.router import register

    with pytest.raises(ValueError, match="must not be blank"):
        register("   ")


def test_register_rejects_non_string_event_type():
    from agent.router import register

    with pytest.raises(TypeError, match="must be a string"):
        register(None)


def test_register_normalizes_whitespace_around_event_type():
    from agent.router import register, resolve
    from agent.events import Event

    @register("  custom_event  ")
    class _CustomHandler:
        pass

    trigger = Event(
        id="evt-custom",
        source_id="test",
        type="custom_event",
        ts="2024-01-01T00:00:00",
        data={},
    )

    handler = resolve(trigger)
    assert handler.__class__.__name__ == "_CustomHandler"


def test_resolve_normalizes_whitespace_around_trigger_type():
    from agent.router import register, resolve
    from types import SimpleNamespace

    @register("trimmed_event")
    class _TrimmedEventHandler:
        pass

    trigger = SimpleNamespace(type="  trimmed_event\n")

    handler = resolve(trigger)
    assert handler.__class__.__name__ == "_TrimmedEventHandler"


def test_resolve_falls_back_when_trigger_type_is_non_string():
    import agent.handlers.default
    from agent.router import resolve
    from types import SimpleNamespace
    from agent.handlers.default import DefaultHandler

    trigger = SimpleNamespace(type=123)

    handler = resolve(trigger)
    assert isinstance(handler, DefaultHandler)


def test_resolve_falls_back_when_trigger_type_is_blank_after_normalization():
    import agent.handlers.default
    from agent.router import resolve
    from types import SimpleNamespace
    from agent.handlers.default import DefaultHandler

    trigger = SimpleNamespace(type="  \n\t  ")

    handler = resolve(trigger)
    assert isinstance(handler, DefaultHandler)


def test_resolve_falls_back_when_trigger_has_no_type_attribute():
    import agent.handlers.default
    from agent.router import resolve
    from types import SimpleNamespace
    from agent.handlers.default import DefaultHandler

    trigger = SimpleNamespace()

    handler = resolve(trigger)
    assert isinstance(handler, DefaultHandler)
