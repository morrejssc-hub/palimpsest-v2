"""CIResultHandler — handles commit/tag CI events with different semantics."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

from palimpsest_contracts.models import CIResultData

from .base import Handler
from ..router import register

if TYPE_CHECKING:
    from ..events import EventStoreClient, Event


@register("tag_ci_result")
@register("commit_ci_result")
@register("ci_result")
class CIResultHandler(Handler):
    """Handle CI result events for repair or succession evaluation."""

    def query_context(self, client: "EventStoreClient", trigger: "Event") -> list[dict]:
        payload = CIResultData.model_validate(trigger.data)
        raw_trigger_type = getattr(trigger, "type", "commit_ci_result")
        trigger_type = str(raw_trigger_type).strip() if raw_trigger_type is not None else ""
        if not trigger_type:
            trigger_type = "commit_ci_result"
        is_succession = trigger_type == "tag_ci_result"
        pr_number = payload.pr_number
        passed = payload.passed
        branch = payload.branch
        test_output = payload.test_output
        build_log = payload.build_log

        # Query related events (the work that led to this PR)
        related = []
        if pr_number:
            # Get recent agent_end events to understand what work was done
            related = client.query(limit=30, order="desc")
            related = [e for e in related if e.type in (
                "agent_start", "agent_end", "git_commit", "llm_response", "tool_result"
            )][:20]

        timeline = "\n".join(
            f"[{e.ts.split('T')[1][:8]}] {e.type}"
            for e in reversed(related)
        )

        content_parts = [
            f"## CI Result ({trigger_type})\n",
            f"- Branch: `{branch}`",
            f"- Repo Ref: `{payload.repo_ref}`",
            f"- Commit: `{payload.commit_sha}`",
            f"- Status: {'✅ PASSED' if passed else '❌ FAILED'}",
        ]
        if pr_number:
            content_parts.append(f"- PR: `{pr_number}`")

        if test_output:
            content_parts.append(f"\n### Test Output\n```\n{test_output[:2000]}\n```")

        if build_log:
            content_parts.append(f"\n### Build Log\n```\n{build_log[:1000]}\n```")

        if timeline:
            content_parts.append(f"\n### Recent Work Timeline\n```\n{timeline}\n```")

        if is_succession:
            content_parts.append(
                "\n## Your Task (Succession Evaluation)\n\n"
                "This run was triggered by `tag_ci_result`, which starts generation evaluation.\n"
                "1. If CI passed: write `generation_evaluation` (approved=true) after your checks.\n"
                "2. If CI failed: write `generation_evaluation` (approved=false) with clear reason.\n"
                "3. No merge step is needed (this repo evolves on main).\n"
                "4. If and only if ready, explicitly write `generation_handoff`; otherwise Supervisor may auto-handoff after successful completion."
            )
        else:
            content_parts.append(
                "\n## Your Task (Commit CI Repair)\n\n"
                "This run was triggered by same-generation CI (`commit_ci_result` or legacy `ci_result`).\n"
                "1. Diagnose failures and fix code if needed.\n"
                "2. Do NOT emit `generation_evaluation` or `generation_handoff` in this path.\n"
                "3. Keep output focused on repair status and next actionable change."
            )

        return [{"role": "user", "content": "\n".join(content_parts)}]
