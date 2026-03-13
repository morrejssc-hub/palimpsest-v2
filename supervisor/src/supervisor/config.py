import os
from dataclasses import dataclass, field


@dataclass
class SupervisorConfig:
    eventstore_url: str = field(default_factory=lambda: os.environ.get("EVENTSTORE_URL", "http://localhost:8000"))
    poll_interval: float = field(default_factory=lambda: float(os.environ.get("SUPERVISOR_POLL_INTERVAL", "30.0")))
    api_port: int = field(default_factory=lambda: int(os.environ.get("SUPERVISOR_API_PORT", "8080")))
    checkpoint_interval: float = field(default_factory=lambda: float(os.environ.get("SUPERVISOR_CHECKPOINT_INTERVAL", "60.0")))
    continuation_idle_seconds: float = field(default_factory=lambda: float(os.environ.get("SUPERVISOR_CONTINUATION_IDLE_SECONDS", "120.0")))
    failure_pause_threshold: int = field(default_factory=lambda: int(os.environ.get("SUPERVISOR_FAILURE_PAUSE_THRESHOLD", "3")))
    agent_command: str = field(default_factory=lambda: os.environ.get("AGENT_COMMAND", "python -m agent.main"))
    workspace_path: str = field(default_factory=lambda: os.environ.get("WORKSPACE_PATH", "/workspace"))
    constitution_path: str = field(default_factory=lambda: os.environ.get("CONSTITUTION_PATH", "/constitution/constitution.md"))
    webhook_url: str = field(default_factory=lambda: os.environ.get("SUPERVISOR_WEBHOOK_URL", ""))
    gitea_base_url: str = field(default_factory=lambda: os.environ.get("GITEA_BASE_URL", "http://localhost:3000"))
    gitea_owner: str = field(default_factory=lambda: os.environ.get("GITEA_OWNER", "palimpsest"))
    gitea_repo: str = field(default_factory=lambda: os.environ.get("GITEA_REPO", "palimpsest-v2"))

    def get_agent_env(self) -> dict[str, str]:
        env = {
            "EVENTSTORE_URL": self.eventstore_url,
            "WORKSPACE_PATH": self.workspace_path,
            "CONSTITUTION_PATH": self.constitution_path,
            "IDENTITY_PATH": os.environ.get("IDENTITY_PATH", "/workspace/repo/identity.md"),
            "SYSTEM_PROMPT_PATH": os.environ.get("SYSTEM_PROMPT_PATH", "/workspace/repo/system.md"),
        }
        for key in ["LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"]:
            if val := os.environ.get(key):
                env[key] = val
        if val := os.environ.get("GITEA_TOKEN"):
            env["GITEA_TOKEN"] = val
        return env

    def resolved_webhook_url(self, in_k8s: bool) -> str:
        if self.webhook_url:
            return self.webhook_url
        if in_k8s:
            return f"http://supervisor-api:8080/webhook"
        return f"http://127.0.0.1:{self.api_port}/webhook"


def load_config() -> SupervisorConfig:
    return SupervisorConfig()
