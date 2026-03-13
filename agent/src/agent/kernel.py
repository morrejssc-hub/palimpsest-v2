"""Agent execution kernel with gateway and observation boundaries."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Callable

from .llm import LLMClient, LLMResponse
from .tools import ToolDef


class KernelState(StrEnum):
    IDLE = "idle"
    RUN_PREPARED = "run_prepared"
    TURN_ACTIVE = "turn_active"
    ASSISTANT_STREAMING = "assistant_streaming"
    TOOL_EXECUTING = "tool_executing"
    TURN_SETTLED = "turn_settled"
    COMPLETED = "completed"
    FAILED = "failed"
    ABORTED = "aborted"


@dataclass(frozen=True, slots=True)
class KernelRunSpec:
    run_id: str
    system_prompt: str
    context_messages: list[dict[str, Any]]
    tools: list[str] = field(default_factory=list)
    model_config: dict[str, Any] = field(default_factory=dict)
    limits: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    initial_user_message: str = ""


@dataclass(frozen=True, slots=True)
class KernelObservation:
    name: str
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class KernelResult:
    final_output: str = ""
    final_message: dict[str, Any] | None = None
    stop_reason: str = ""
    tool_summary: dict[str, Any] = field(default_factory=dict)
    usage_summary: dict[str, Any] = field(default_factory=dict)
    failure: str = ""


class ModelGateway:
    """Gateway for model invocation boundaries."""

    def __init__(self, llm: LLMClient):
        self._llm = llm

    def chat(self, messages: list[dict[str, Any]], tool_schemas: list[dict[str, Any]]) -> LLMResponse:
        return self._llm.chat(messages, tool_schemas or None)


class ToolGateway:
    """Gateway for tool invocation boundaries."""

    def __init__(self, tools: dict[str, ToolDef]):
        self._tools = tools

    def execute(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        tool = self._tools.get(name)
        if tool is None:
            return f"Error: unknown tool '{name}'", True
        try:
            result = tool.handler(**args)
            return result, result.startswith("Error:")
        except Exception as exc:  # pragma: no cover - defensive wrapper
            return f"Error: {exc}", True


class TraceTranslator:
    """Translate kernel observations into EventStore domain events."""

    def __init__(self, client: Any):
        self._client = client

    def __call__(self, observation: KernelObservation) -> None:
        name = observation.name
        payload = observation.payload
        if name == "turn_started":
            self._client.append("turn_start", {"turn": payload.get("turn", 0)})
            return
        if name == "assistant_started":
            self._client.append(
                "llm_request",
                {
                    "turn": payload.get("turn", 0),
                    "message_count": payload.get("message_count", 0),
                    "tool_count": payload.get("tool_count", 0),
                },
            )
            return
        if name == "assistant_finished":
            self._client.append(
                "llm_response",
                {
                    "model": payload.get("model", ""),
                    "prompt_tokens": payload.get("prompt_tokens", 0),
                    "completion_tokens": payload.get("completion_tokens", 0),
                    "total_tokens": payload.get("total_tokens", 0),
                    "latency_ms": payload.get("latency_ms", 0),
                    "content_preview": payload.get("content_preview", ""),
                    "turn": payload.get("turn", 0),
                },
            )
            return
        if name == "tool_started":
            self._client.append(
                "tool_exec",
                {
                    "name": payload.get("name", ""),
                    "args": payload.get("args", {}),
                },
            )
            return
        if name == "tool_finished":
            self._client.append(
                "tool_result",
                {
                    "name": payload.get("name", ""),
                    "success": payload.get("success", False),
                    "result_preview": payload.get("result_preview", ""),
                },
            )
            return
        if name == "turn_finished":
            self._client.append(
                "turn_end",
                {
                    "turn": payload.get("turn", 0),
                    "final": payload.get("final", False),
                },
            )
            return
        if name == "run_finished" and payload.get("stop_reason") == "max_turns":
            self._client.append("max_turns_reached", {"max_turns": payload.get("max_turns", 0)})


class KernelRunner:
    """Reducer-style kernel runner that emits normalized observations."""

    def __init__(
        self,
        *,
        llm: LLMClient,
        tools: dict[str, ToolDef],
        on_observation: Callable[[KernelObservation], None] | None = None,
    ):
        self._model_gateway = ModelGateway(llm)
        self._tool_gateway = ToolGateway(tools)
        self._tools = tools
        self._on_observation = on_observation or (lambda _obs: None)
        self._state = KernelState.IDLE

    def _emit(self, name: str, payload: dict[str, Any] | None = None) -> None:
        self._on_observation(KernelObservation(name=name, payload=payload or {}))

    def run(self, spec: KernelRunSpec, *, max_turns: int | None = None) -> KernelResult:
        self._state = KernelState.RUN_PREPARED
        tool_schemas = [td.schema for td in self._tools.values()]
        all_messages: list[dict[str, Any]] = [{"role": "system", "content": spec.system_prompt}, *spec.context_messages]
        if spec.initial_user_message:
            all_messages.append({"role": "user", "content": spec.initial_user_message})

        turn_limit = max_turns or int(spec.limits.get("max_turns", 20))
        prompt_tokens = 0
        completion_tokens = 0
        tool_calls = 0
        tool_errors = 0
        final_output = ""
        final_message: dict[str, Any] | None = None

        self._emit("run_started", {"run_id": spec.run_id, "tool_count": len(tool_schemas)})

        try:
            for turn in range(turn_limit):
                self._state = KernelState.TURN_ACTIVE
                self._emit(
                    "turn_started",
                    {"turn": turn, "message_count": len(all_messages), "tool_count": len(tool_schemas)},
                )

                self._state = KernelState.ASSISTANT_STREAMING
                self._emit(
                    "assistant_started",
                    {"turn": turn, "message_count": len(all_messages), "tool_count": len(tool_schemas)},
                )
                response = self._model_gateway.chat(all_messages, tool_schemas)
                prompt_tokens += response.prompt_tokens
                completion_tokens += response.completion_tokens
                self._emit(
                    "assistant_finished",
                    {
                        "turn": turn,
                        "model": response.model,
                        "prompt_tokens": response.prompt_tokens,
                        "completion_tokens": response.completion_tokens,
                        "total_tokens": response.total_tokens,
                        "latency_ms": response.latency_ms,
                        "content_preview": (response.content or "")[:300],
                    },
                )

                assistant_msg: dict[str, Any] = {"role": "assistant", "content": response.content}
                if response.tool_calls:
                    assistant_msg["tool_calls"] = [
                        {"id": tc.id, "type": "function", "function": {"name": tc.name, "arguments": json.dumps(tc.args)}}
                        for tc in response.tool_calls
                    ]
                all_messages.append(assistant_msg)
                final_message = assistant_msg

                if not response.tool_calls:
                    final_output = response.content
                    self._state = KernelState.TURN_SETTLED
                    self._emit("turn_finished", {"turn": turn, "final": True})
                    self._state = KernelState.COMPLETED
                    self._emit("run_finished", {"run_id": spec.run_id, "stop_reason": "completed"})
                    return KernelResult(
                        final_output=final_output,
                        final_message=final_message,
                        stop_reason="completed",
                        tool_summary={"calls": tool_calls, "errors": tool_errors},
                        usage_summary={
                            "prompt_tokens": prompt_tokens,
                            "completion_tokens": completion_tokens,
                            "total_tokens": prompt_tokens + completion_tokens,
                        },
                    )

                for tc in response.tool_calls:
                    self._state = KernelState.TOOL_EXECUTING
                    self._emit("tool_started", {"turn": turn, "name": tc.name, "args": tc.args})
                    tool_calls += 1
                    result, is_error = self._tool_gateway.execute(tc.name, tc.args)
                    if is_error:
                        tool_errors += 1
                    self._emit(
                        "tool_finished",
                        {
                            "turn": turn,
                            "name": tc.name,
                            "success": not is_error,
                            "result_preview": result[:300],
                        },
                    )
                    all_messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

                self._state = KernelState.TURN_SETTLED
                self._emit("turn_finished", {"turn": turn, "final": False})
                final_output = response.content

            self._state = KernelState.COMPLETED
            self._emit("run_finished", {"run_id": spec.run_id, "stop_reason": "max_turns", "max_turns": turn_limit})
            return KernelResult(
                final_output=final_output,
                final_message=final_message,
                stop_reason="max_turns",
                tool_summary={"calls": tool_calls, "errors": tool_errors},
                usage_summary={
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": prompt_tokens + completion_tokens,
                },
            )
        except Exception as exc:
            self._state = KernelState.FAILED
            self._emit("run_failed", {"run_id": spec.run_id, "error": str(exc)})
            raise
