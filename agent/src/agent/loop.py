"""Compatibility wrapper that runs the kernel and emits translated events."""
from __future__ import annotations

from typing import Any

from .events import EventStoreClient
from .kernel import KernelRunSpec, KernelRunner, TraceTranslator
from .llm import LLMClient
from .tools import ToolDef


def run(
    system_prompt: str,
    messages: list[dict[str, Any]],
    tools: dict[str, ToolDef],
    llm: LLMClient,
    client: EventStoreClient,
    max_turns: int = 20,
) -> str:
    runner = KernelRunner(
        llm=llm,
        tools=tools,
        on_observation=TraceTranslator(client),
    )
    result = runner.run(
        KernelRunSpec(
            run_id="react-loop",
            system_prompt=system_prompt,
            context_messages=messages,
            tools=list(tools.keys()),
            model_config={},
            limits={"max_turns": max_turns},
        ),
        max_turns=max_turns,
    )
    return result.final_output
