"""HandoffHandler — triggered when succession finalizes a new generation via generation_handoff."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

from palimpsest_contracts.models import GenerationHandoffData

from .base import Handler
from ..router import register

if TYPE_CHECKING:
    from ..events import EventStoreClient, Event


@register("generation_handoff")
class HandoffHandler(Handler):
    """Handle generational handoff: inherit the finalized anchor and context from the previous generation."""

    def query_context(self, client: "EventStoreClient", trigger: "Event") -> list[dict]:
        payload = GenerationHandoffData.model_validate(trigger.data)
        prev_gen = payload.from_generation
        goal_context = payload.goal_context
        unfinished = payload.unfinished
        approved_changes = payload.approved_changes
        repo_ref = payload.repo_ref
        commit_sha = payload.commit_sha

        parts = [
            "## Generational Handoff\n",
            f"You are the successor of generation `{prev_gen}`. "
            "You inherit the accumulated context and any unfinished work.\n",
        ]

        if goal_context:
            parts.append(f"### Inherited Goal Context\n{goal_context}")

        if unfinished:
            parts.append(f"### Unfinished Work from Previous Generation\n{unfinished}")

        if approved_changes:
            parts.append(f"### Recently Approved Changes\n{approved_changes}")

        if repo_ref or commit_sha:
            parts.append(
                "### Finalized Code Anchor\n"
                f"- repo_ref: `{repo_ref or '(none)'}`\n"
                f"- commit_sha: `{commit_sha or '(none)'}`"
            )

        # Query recent successful events for continuity
        recent = client.query(limit=20, order="desc")
        recent_types = [e.type for e in recent[:10]]
        parts.append(f"\n### Recent Event Types (newest first)\n{', '.join(recent_types)}")

        parts.append(
            "\n## Your Task\n\n"
            "Continue the evolution. Review the handoff context, assess what needs to be done next, "
            "and begin your first cycle of improvement."
        )

        return [{"role": "user", "content": "\n".join(parts)}]
