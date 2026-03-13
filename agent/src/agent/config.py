"""Configuration — fixed env vars + Supervisor-injected CLI args."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass
class Config:
    # === Fixed config (env vars / ConfigMap) — stable across generations ===
    eventstore_url: str = field(default_factory=lambda: os.environ.get("EVENTSTORE_URL", "http://eventstore:8000"))
    llm_base_url: str = field(default_factory=lambda: os.environ.get("LLM_BASE_URL", "http://litellm:4000/v1"))
    llm_api_key: str = field(default_factory=lambda: os.environ.get("LLM_API_KEY", ""))
    llm_model: str = field(default_factory=lambda: os.environ.get("LLM_MODEL", "gpt-4o"))
    constitution_path: str = field(default_factory=lambda: os.environ.get("CONSTITUTION_PATH", "/constitution/identity.md"))
    workspace_path: str = field(default_factory=lambda: os.environ.get("WORKSPACE_PATH", "/workspace"))
    identity_path: str = field(default_factory=lambda: os.environ.get("IDENTITY_PATH", os.path.join(os.environ.get("WORKSPACE_PATH", "/workspace"), "identity.md")))
    system_prompt_path: str = field(default_factory=lambda: os.environ.get("SYSTEM_PROMPT_PATH", os.path.join(os.environ.get("WORKSPACE_PATH", "/workspace"), "system.md")))
    max_turns: int = field(default_factory=lambda: int(os.environ.get("MAX_TURNS", "20")))
    shell_timeout: int = field(default_factory=lambda: int(os.environ.get("SHELL_TIMEOUT", "30")))

    # === Generational info (injected by Supervisor as CLI args) ===
    agent_id: str = "agent-gen0"
    generation: int = 0
    trigger_event_id: str = ""
    turn_id: str = ""
    job_id: str = ""
    git_repo_url: str = field(default_factory=lambda: os.environ.get("GIT_REPO_URL", ""))
    git_source_ref: str = field(default_factory=lambda: os.environ.get("GIT_SOURCE_REF", ""))
    git_target_ref: str = field(default_factory=lambda: os.environ.get("GIT_TARGET_REF", ""))
    git_flow_type: str = field(default_factory=lambda: os.environ.get("GIT_FLOW_TYPE", ""))
    git_job_branch: str = field(default_factory=lambda: os.environ.get("GIT_JOB_BRANCH", ""))

    def __post_init__(self):
        if not self.llm_api_key:
            pass


def load_config(
    agent_id: str = "agent-gen0",
    generation: int = 0,
    trigger_event_id: str = "",
    turn_id: str = "",
    job_id: str = "",
) -> Config:
    return Config(
        agent_id=agent_id,
        generation=generation,
        trigger_event_id=trigger_event_id,
        turn_id=turn_id,
        job_id=job_id,
    )
