#!/usr/bin/env python3
"""Supervisor monitoring CLI.

This script queries EventStore via `kubectl exec deploy/eventstore -- curl ...`
and provides higher-level diagnostics for orchestration flow.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode


JOB_TERMINAL_TYPES = {"job_succeeded", "job_failed", "job_observed_succeeded", "job_observed_failed"}
DEFAULT_PENDING_TRIGGER_TYPES = {"commit_ci_result", "tag_ci_result", "operator_intervention", "generation_evaluation"}
KEY_EVENT_TYPES = {
    "commit_ci_result",
    "tag_ci_result",
    "evaluation_started",
    "generation_evaluation",
    "generation_handoff",
    "evaluation_end",
    "operator_intervention",
    "operator_intervention_started",
    "operator_intervention_ended",
    "turn_dispatched",
    "job_started",
    "job_succeeded",
    "job_failed",
    "job_observed_succeeded",
    "job_observed_failed",
    "supervisor_started",
    "supervisor_state_rebuilt",
    "supervisor_checkpoint",
    "supervisor_paused",
}


def _parse_ts(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except Exception:
        return None


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _single_line(value: Any, limit: int = 180) -> str:
    text = " ".join(str(value).split())
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _run(command: list[str]) -> str:
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "command failed").strip()
        raise RuntimeError(detail)
    return result.stdout


def _kubectl_exec(namespace: str, target: str, shell_command: str) -> str:
    return _run(["kubectl", "-n", namespace, "exec", target, "--", "sh", "-lc", shell_command])


def _fetch_events(namespace: str, target: str, eventstore_url: str, limit: int, order: str) -> list[dict[str, Any]]:
    base = eventstore_url.rstrip("/")
    query = urlencode({"limit": limit, "order": order})
    inner = f"curl -s {shlex.quote(f'{base}/events?{query}')}"
    raw = _kubectl_exec(namespace, target, inner).strip()
    if not raw:
        return []
    payload = json.loads(raw)
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = payload.get("items") or payload.get("events") or []
    else:
        rows = []
    return [_normalize_event(row) for row in rows if isinstance(row, dict)]


def _normalize_event(event: dict[str, Any]) -> dict[str, Any]:
    data = event.get("data")
    source = event.get("source")
    source_id = event.get("source_id")
    if not source_id and isinstance(source, dict):
        source_id = source.get("id", "")
    return {
        "id": str(event.get("id", "")),
        "type": str(event.get("type", "")),
        "source_id": str(source_id or ""),
        "ts": str(event.get("ts") or event.get("timestamp") or ""),
        "data": data if isinstance(data, dict) else {},
        "raw": event,
    }


def _event_generation(event: dict[str, Any]) -> str:
    data = event.get("data", {})
    for key in ("generation", "to_generation", "from_generation", "target_generation"):
        if key in data and data.get(key) not in (None, ""):
            return str(data.get(key))
    return ""


def _event_summary(event: dict[str, Any]) -> str:
    data = event.get("data", {})
    fields: list[str] = []
    for key in (
        "generation",
        "from_generation",
        "to_generation",
        "passed",
        "status",
        "action",
        "trigger_event_type",
        "evaluation_id",
        "job_id",
        "turn_id",
        "repo_ref",
        "commit_sha",
    ):
        value = data.get(key)
        if value in (None, "", []):
            continue
        fields.append(f"{key}={value}")
    if data.get("reason"):
        fields.append(f"reason={_single_line(data['reason'], limit=90)}")
    if data.get("detail"):
        fields.append(f"detail={_single_line(data['detail'], limit=90)}")
    return ", ".join(fields)


def _apply_filters(events: list[dict[str, Any]], args) -> list[dict[str, Any]]:
    type_filter = set()
    for item in args.type or []:
        for part in str(item).split(","):
            token = part.strip()
            if token:
                type_filter.add(token)

    out: list[dict[str, Any]] = []
    for event in events:
        if type_filter and event["type"] not in type_filter:
            continue
        if args.source and event["source_id"] != args.source:
            continue
        if args.generation is not None:
            matched = False
            for key in ("generation", "from_generation", "to_generation", "target_generation"):
                if event["data"].get(key) == args.generation:
                    matched = True
                    break
            if not matched:
                continue
        if args.job_id and event["data"].get("job_id") != args.job_id:
            continue
        if args.turn_id and event["data"].get("turn_id") != args.turn_id:
            continue
        if args.contains:
            haystack = json.dumps(event["raw"], ensure_ascii=False, sort_keys=True)
            if args.contains not in haystack:
                continue
        out.append(event)
    return out


def _active_turns(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    turns: dict[str, dict[str, Any]] = {}
    for event in sorted(events, key=lambda item: (item["ts"], item["id"])):
        if event["type"] == "turn_dispatched":
            turn_id = str(event["data"].get("turn_id", ""))
            if turn_id:
                turns[turn_id] = event
        if event["type"] in JOB_TERMINAL_TYPES:
            turn_id = str(event["data"].get("turn_id", ""))
            if turn_id:
                turns.pop(turn_id, None)
    return turns


def _pending_triggers(events: list[dict[str, Any]], trigger_types: set[str]) -> list[dict[str, Any]]:
    dispatched_trigger_ids = {
        str(event["data"].get("trigger_event_id", ""))
        for event in events
        if event["type"] == "turn_dispatched"
    }
    pending = [
        event
        for event in events
        if event["type"] in trigger_types and event["id"] not in dispatched_trigger_ids
    ]
    pending.sort(key=lambda item: (item["ts"], item["id"]))
    return pending


def cmd_events(args) -> int:
    events = _fetch_events(args.namespace, args.eventstore_target, args.eventstore_url, args.limit, args.order)
    filtered = _apply_filters(events, args)

    if args.json:
        rows = [event["raw"] for event in filtered[: args.max_rows]]
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    print(f"events={len(filtered)} (window={len(events)}, limit={args.limit}, order={args.order})")
    for event in filtered[: args.max_rows]:
        summary = _event_summary(event)
        line = f"{event['ts']} | {event['type']} | source={event['source_id'] or '-'}"
        if summary:
            line += f" | {summary}"
        print(line)
    return 0


def cmd_stats(args) -> int:
    events = _fetch_events(args.namespace, args.eventstore_target, args.eventstore_url, args.limit, args.order)
    filtered = _apply_filters(events, args)
    by_type = Counter(event["type"] for event in filtered)
    by_source = Counter(event["source_id"] or "-" for event in filtered)
    active_turns = _active_turns(filtered)
    pending = _pending_triggers(filtered, DEFAULT_PENDING_TRIGGER_TYPES)

    print(f"window={len(events)} filtered={len(filtered)}")
    print("")
    print("type counts:")
    for event_type, count in by_type.most_common():
        print(f"  {event_type:28} {count}")
    print("")
    print("source counts:")
    for source_id, count in by_source.most_common():
        print(f"  {source_id:28} {count}")
    print("")
    print(f"active_turns={len(active_turns)}")
    for turn_id, dispatch_event in sorted(active_turns.items(), key=lambda item: item[1]["ts"]):
        data = dispatch_event["data"]
        print(
            "  "
            f"{dispatch_event['ts']} turn_id={turn_id} "
            f"job_id={data.get('job_id', '')} gen={data.get('generation', '')} "
            f"trigger={data.get('trigger_event_type', '')}:{data.get('trigger_event_id', '')}"
        )
    print("")
    print(f"pending_trigger_events={len(pending)}")
    now = _now_utc()
    for event in pending[: args.max_rows]:
        age = ""
        parsed = _parse_ts(event["ts"])
        if parsed is not None:
            age = f" age={int((now - parsed).total_seconds())}s"
        print(f"  {event['ts']} {event['type']} id={event['id']}{age}")
    return 0


def _find_events_by_trigger(events: list[dict[str, Any]], trigger_event_id: str) -> list[dict[str, Any]]:
    if not trigger_event_id:
        return []
    rows = [
        event
        for event in events
        if event["type"] == "turn_dispatched" and str(event["data"].get("trigger_event_id", "")) == trigger_event_id
    ]
    rows.sort(key=lambda item: (item["ts"], item["id"]))
    return rows


def _terminal_for_turn(events: list[dict[str, Any]], turn_id: str) -> dict[str, Any] | None:
    if not turn_id:
        return None
    rows = [event for event in events if event["type"] in JOB_TERMINAL_TYPES and str(event["data"].get("turn_id", "")) == turn_id]
    rows.sort(key=lambda item: (item["ts"], item["id"]))
    return rows[-1] if rows else None


def cmd_pipeline(args) -> int:
    events = _fetch_events(args.namespace, args.eventstore_target, args.eventstore_url, args.limit, "desc")
    events.sort(key=lambda item: (item["ts"], item["id"]))

    seeds = [event for event in reversed(events) if event["type"] == args.trigger_type][: args.chains]
    if not seeds:
        print(f"no trigger events found: {args.trigger_type}")
        return 0

    for idx, seed in enumerate(seeds, start=1):
        repo_ref = str(seed["data"].get("repo_ref", ""))
        commit_sha = str(seed["data"].get("commit_sha", ""))
        print(f"=== chain#{idx} trigger={seed['type']} id={seed['id']} ts={seed['ts']} ===")
        print(f"seed: repo_ref={repo_ref} commit_sha={commit_sha} passed={seed['data'].get('passed')}")

        first_dispatches = _find_events_by_trigger(events, seed["id"])
        if not first_dispatches:
            print("  - no turn_dispatched yet")
            print("")
            continue

        for dispatch in first_dispatches:
            turn_id = str(dispatch["data"].get("turn_id", ""))
            print(
                "  "
                f"- turn_dispatched id={dispatch['id']} ts={dispatch['ts']} "
                f"gen={dispatch['data'].get('generation')} turn_id={turn_id}"
            )
            terminal = _terminal_for_turn(events, turn_id)
            if terminal:
                print(
                    "    "
                    f"terminal={terminal['type']} ts={terminal['ts']} "
                    f"job_id={terminal['data'].get('job_id', '')}"
                )
            else:
                print("    terminal=pending")

        related = [
            event
            for event in events
            if event["type"] in {"evaluation_started", "generation_evaluation", "generation_handoff", "evaluation_end"}
            and (
                (repo_ref and event["data"].get("repo_ref") == repo_ref)
                or (commit_sha and event["data"].get("commit_sha") == commit_sha)
            )
        ]
        related.sort(key=lambda item: (item["ts"], item["id"]))
        if related:
            print("  - evaluation events:")
            for event in related:
                print(f"    {event['ts']} {event['type']} id={event['id']} {_event_summary(event)}")

                if event["type"] == "generation_evaluation":
                    follow_dispatches = _find_events_by_trigger(events, event["id"])
                    for follow in follow_dispatches:
                        follow_turn_id = str(follow["data"].get("turn_id", ""))
                        print(
                            "      "
                            f"turn_dispatched ts={follow['ts']} gen={follow['data'].get('generation')} "
                            f"turn_id={follow_turn_id}"
                        )
                        follow_terminal = _terminal_for_turn(events, follow_turn_id)
                        if follow_terminal:
                            print(
                                "      "
                                f"terminal={follow_terminal['type']} ts={follow_terminal['ts']} "
                                f"job_id={follow_terminal['data'].get('job_id', '')}"
                            )
                        else:
                            print("      terminal=pending")
        else:
            print("  - no evaluation_* events matched by repo_ref/commit_sha")
        print("")
    return 0


def cmd_jobs(args) -> int:
    print("== kubernetes jobs ==")
    try:
        print(_run(["kubectl", "-n", args.namespace, "get", "jobs", "--sort-by=.metadata.creationTimestamp"]).rstrip())
    except Exception as exc:
        print(f"error: {exc}")
    print("")

    print("== kubernetes pods ==")
    try:
        print(_run(["kubectl", "-n", args.namespace, "get", "pods", "-o", "wide"]).rstrip())
    except Exception as exc:
        print(f"error: {exc}")
    print("")

    print("== active turns from event window ==")
    try:
        events = _fetch_events(args.namespace, args.eventstore_target, args.eventstore_url, args.limit, "desc")
        active_turns = _active_turns(events)
        if not active_turns:
            print("none")
        else:
            for turn_id, dispatch_event in sorted(active_turns.items(), key=lambda item: item[1]["ts"]):
                data = dispatch_event["data"]
                print(
                    f"{dispatch_event['ts']} turn_id={turn_id} job_id={data.get('job_id', '')} "
                    f"gen={data.get('generation', '')} trigger={data.get('trigger_event_type', '')}"
                )
    except Exception as exc:
        print(f"error: {exc}")
    return 0


def cmd_snapshot(args) -> int:
    print(f"=== snapshot ts={datetime.now().isoformat()} namespace={args.namespace} ===")
    print("")
    cmd_jobs(args)
    print("")
    print("== stats ==")
    stats_args = argparse.Namespace(**vars(args))
    stats_args.max_rows = min(args.max_rows, 30)
    cmd_stats(stats_args)
    print("")
    print("== key events ==")
    events_args = argparse.Namespace(**vars(args))
    events_args.type = list(KEY_EVENT_TYPES)
    events_args.max_rows = min(args.max_rows, 50)
    events_args.json = False
    cmd_events(events_args)
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Supervisor monitoring CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-n", "--namespace", default="palimpsest")
    common.add_argument("--eventstore-target", default="deploy/eventstore")
    common.add_argument("--eventstore-url", default="http://127.0.0.1:8000")
    common.add_argument("--watch", type=int, default=0, help="repeat every N seconds")
    common.add_argument("--max-rows", type=int, default=80)

    events = sub.add_parser("events", help="list events with filters", parents=[common])
    events.add_argument("--limit", type=int, default=200)
    events.add_argument("--order", choices=("asc", "desc"), default="desc")
    events.add_argument("--type", action="append", default=[], help="event type filter (repeat or comma-separated)")
    events.add_argument("--source", default="")
    events.add_argument("--generation", type=int, default=None)
    events.add_argument("--job-id", default="")
    events.add_argument("--turn-id", default="")
    events.add_argument("--contains", default="")
    events.add_argument("--json", action="store_true")

    stats = sub.add_parser("stats", help="window counters and backlog diagnostics", parents=[common])
    stats.add_argument("--limit", type=int, default=400)
    stats.add_argument("--order", choices=("asc", "desc"), default="desc")
    stats.add_argument("--type", action="append", default=[], help="event type filter (repeat or comma-separated)")
    stats.add_argument("--source", default="")
    stats.add_argument("--generation", type=int, default=None)
    stats.add_argument("--job-id", default="")
    stats.add_argument("--turn-id", default="")
    stats.add_argument("--contains", default="")

    pipeline = sub.add_parser("pipeline", help="trace generation pipeline from trigger events", parents=[common])
    pipeline.add_argument("--limit", type=int, default=600)
    pipeline.add_argument("--trigger-type", default="tag_ci_result")
    pipeline.add_argument("--chains", type=int, default=5)

    jobs = sub.add_parser("jobs", help="k8s jobs/pods plus event-derived active turns", parents=[common])
    jobs.add_argument("--limit", type=int, default=600)

    snapshot = sub.add_parser("snapshot", help="combined jobs + stats + key events", parents=[common])
    snapshot.add_argument("--limit", type=int, default=300)
    snapshot.add_argument("--order", choices=("asc", "desc"), default="desc")
    snapshot.add_argument("--type", action="append", default=[])
    snapshot.add_argument("--source", default="")
    snapshot.add_argument("--generation", type=int, default=None)
    snapshot.add_argument("--job-id", default="")
    snapshot.add_argument("--turn-id", default="")
    snapshot.add_argument("--contains", default="")

    return parser


def _run_command(args) -> int:
    if args.command == "events":
        return cmd_events(args)
    if args.command == "stats":
        return cmd_stats(args)
    if args.command == "pipeline":
        return cmd_pipeline(args)
    if args.command == "jobs":
        return cmd_jobs(args)
    if args.command == "snapshot":
        return cmd_snapshot(args)
    print(f"unknown command: {args.command}", file=sys.stderr)
    return 2


def main() -> int:
    parser = _build_parser()
    args = parser.parse_args()

    try:
        if args.watch and args.watch > 0:
            while True:
                if sys.stdout.isatty():
                    os.system("clear")
                code = _run_command(args)
                if code != 0:
                    return code
                time.sleep(args.watch)
        else:
            return _run_command(args)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
