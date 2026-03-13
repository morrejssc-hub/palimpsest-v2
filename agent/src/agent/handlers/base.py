"""Handler base class."""
from __future__ import annotations
from dataclasses import dataclass
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..config import Config
    from ..events import EventStoreClient, Event


class Handler(ABC):
    """Base class for event handlers. Each handler owns:
    1. query_context() — what events to retrieve for this trigger type
    2. to_messages() — how to format those events as LLM initial messages
    """

    @abstractmethod
    def query_context(self, client: "EventStoreClient", trigger: "Event") -> list[dict]:
        """Query the EventStore and return initial LLM messages."""
        ...

    def execute(self, config: "Config", client: "EventStoreClient", trigger: "Event") -> "ExecutionResult":
        """Assemble context and run the shared ReAct loop."""
        from ..context import read_text_file, build_system_prompt, read_workspace_snapshot
        from ..tools import build_tools, ToolContext
        from ..llm import LLMClient
        from .. import loop
        from pathlib import Path

        constitution = read_text_file(config.constitution_path)
        system_prompt_text = read_text_file(config.system_prompt_path)
        identity = read_text_file(config.identity_path)
        messages = self.query_context(client, trigger)

        system_prompt = build_system_prompt(
            constitution=constitution,
            system_prompt=system_prompt_text,
            identity=identity,
            context="",   # context already embedded in messages
            trigger_type=trigger.type,
            agent_id=config.agent_id,
            generation=config.generation,
            workspace_snapshot=read_workspace_snapshot(config.workspace_path),
        )

        tool_ctx = ToolContext(
            workspace=Path(config.workspace_path),
            eventstore_url=config.eventstore_url,
            agent_id=config.agent_id,
            shell_timeout=config.shell_timeout,
            event_client=client,
            job_id=config.job_id,
            target_ref=config.git_target_ref,
        )
        tools = build_tools(tool_ctx)

        llm = LLMClient(
            base_url=config.llm_base_url,
            api_key=config.llm_api_key,
            model=config.llm_model,
        )

        try:
            final_output = loop.run(
                system_prompt=system_prompt,
                messages=messages,
                tools=tools,
                llm=llm,
                client=client,
                max_turns=config.max_turns,
            )
            return ExecutionResult(
                explicit_commit_pushed=tool_ctx.explicit_commit_pushed,
                final_output=final_output,
            )
        finally:
            llm.close()


@dataclass
class ExecutionResult:
    explicit_commit_pushed: bool = False
    final_output: str = ""
