"""OpenAI-compatible LLM client.

The LiteLLM instance in k3s exposes an OpenAI-compatible /chat/completions
endpoint. We only need this one endpoint.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class LLMResponse:
    content: str
    tool_calls: list[ToolCall]
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_ms: int


class LLMError(Exception):
    pass


class LLMClient:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: int = 120):
        self.model = model
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            timeout=timeout,
        )

    def close(self):
        self._client.close()

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        """POST /chat/completions and parse the response."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        t0 = time.monotonic()
        try:
            resp = self._client.post("/chat/completions", json=payload)
            resp.raise_for_status()
        except httpx.HTTPStatusError as e:
            body = ""
            try:
                body = e.response.text[:500]
            except Exception:
                pass
            raise LLMError(f"LLM request failed ({e.response.status_code}): {body}") from e
        except httpx.RequestError as e:
            raise LLMError(f"LLM connection error: {e}") from e

        latency_ms = int((time.monotonic() - t0) * 1000)
        return _parse_response(resp.json(), latency_ms)


def _parse_response(data: dict, latency_ms: int) -> LLMResponse:
    choice = data["choices"][0]
    message = choice["message"]
    usage = data.get("usage", {})

    content: str = message.get("content") or ""

    tool_calls: list[ToolCall] = []
    for tc in message.get("tool_calls") or []:
        fn = tc["function"]
        try:
            args = json.loads(fn.get("arguments", "{}"))
        except json.JSONDecodeError:
            args = {}
        tool_calls.append(ToolCall(
            id=tc["id"],
            name=fn["name"],
            args=args,
        ))

    return LLMResponse(
        content=content,
        tool_calls=tool_calls,
        model=data.get("model", ""),
        prompt_tokens=usage.get("prompt_tokens", 0),
        completion_tokens=usage.get("completion_tokens", 0),
        total_tokens=usage.get("total_tokens", 0),
        latency_ms=latency_ms,
    )
