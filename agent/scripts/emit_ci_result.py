#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


_TRUE_VALUES = {"1", "true", "yes", "y", "on"}
_FALSE_VALUES = {"0", "false", "no", "n", "off"}


def _require_non_blank(value: str, *, field: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field} must not be blank")
    return normalized


def _parse_bool(value: str) -> bool:
    lowered = value.strip().lower()
    if lowered in _TRUE_VALUES:
        return True
    if lowered in _FALSE_VALUES:
        return False
    raise ValueError(f"invalid boolean value: {value!r}")


def _validate_commit_sha(value: str) -> str:
    normalized = _require_non_blank(value, field="commit-sha")
    if any(ch.isspace() for ch in normalized):
        raise ValueError("commit-sha must not contain whitespace")
    if not (7 <= len(normalized) <= 64):
        raise ValueError("commit-sha must be 7 to 64 hexadecimal characters")
    if not all(ch in "0123456789abcdefABCDEF" for ch in normalized):
        raise ValueError("commit-sha must be hexadecimal")
    return normalized


def _validate_repo_ref(value: str) -> str:
    normalized = _require_non_blank(value, field="repo-ref")
    if any(ch.isspace() for ch in normalized):
        raise ValueError("repo-ref must not contain whitespace")
    if not normalized.startswith("refs/"):
        raise ValueError("repo-ref must start with 'refs/'")

    suffix = normalized[len("refs/") :]
    if not suffix:
        raise ValueError("repo-ref must include a name after 'refs/'")
    if suffix.startswith("/") or suffix.endswith("/") or "//" in suffix:
        raise ValueError("repo-ref must not contain empty path segments")

    return normalized


def _normalize_eventstore_base(raw_value: str) -> str:
    base = _require_non_blank(raw_value, field="eventstore-url").rstrip("/")
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("eventstore-url must use http or https")
    if not parsed.netloc:
        raise ValueError("eventstore-url must include a host")
    if any(ch.isspace() for ch in parsed.netloc):
        raise ValueError("eventstore-url must not contain whitespace")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("eventstore-url must not include user info")
    if parsed.hostname is None:
        raise ValueError("eventstore-url must include a host")
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError("eventstore-url must include a valid port") from exc
    if parsed.path not in {"", "/"}:
        raise ValueError("eventstore-url must not include a path")
    if parsed.params:
        raise ValueError("eventstore-url must not include path parameters")
    if parsed.query or parsed.fragment:
        raise ValueError("eventstore-url must not include query or fragment")
    return base


def _read_text(path: str, limit: int = 8000) -> str:
    if not path:
        return ""
    p = Path(path)
    if not p.exists():
        return ""

    if limit <= 0:
        return ""

    try:
        data = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        # Keep CI event emission resilient even when optional log files
        # disappear or become unreadable between existence check and read.
        return ""
    if len(data) <= limit:
        return data

    if limit <= 3:
        return "." * limit

    return data[: limit - 3] + "..."


def _request_json(method: str, url: str, payload: dict, timeout: int = 15) -> tuple[int, str]:
    try:
        body = json.dumps(payload).encode("utf-8")
    except (TypeError, ValueError) as exc:
        # Preserve script-level failure handling when payload encoding fails.
        return 0, f"{type(exc).__name__}: {exc}"

    try:
        normalized_method = method.strip().upper()
    except AttributeError:
        return 0, "TypeError: method must be str"

    if not normalized_method:
        return 0, "ValueError: method must not be blank"

    try:
        req = urllib.request.Request(
            url=url,
            data=body,
            method=normalized_method,
            headers={"Content-Type": "application/json"},
        )
    except (TypeError, ValueError) as exc:
        # Malformed URLs should produce a normal script-level failure path rather than
        # crashing with an uncaught exception.
        return 0, f"{type(exc).__name__}: {exc}"

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content = resp.read().decode("utf-8", errors="replace")
            return resp.getcode(), content
    except urllib.error.HTTPError as exc:
        try:
            content = exc.read().decode("utf-8", errors="replace")
        except Exception as read_exc:
            content = f"{type(read_exc).__name__}: {read_exc}"
        return exc.code, content
    except (urllib.error.URLError, TimeoutError, OSError, TypeError, ValueError) as exc:
        return 0, f"{type(exc).__name__}: {exc}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Emit CI result event to EventStore.")
    parser.add_argument("--eventstore-url", required=True)
    parser.add_argument("--source-id", default="gitea-ci")
    parser.add_argument(
        "--event-type",
        default="commit_ci_result",
        choices=("commit_ci_result", "ci_result", "tag_ci_result"),
        help="event type to emit",
    )
    parser.add_argument("--passed", required=True, help="true/false")
    parser.add_argument("--repo-ref", required=True, help="e.g. refs/tags/gen-0-anchor")
    parser.add_argument("--commit-sha", required=True)
    parser.add_argument("--branch", default="")
    parser.add_argument("--test-output-file", default="")
    parser.add_argument("--build-log-file", default="")
    args = parser.parse_args()

    try:
        base = _normalize_eventstore_base(args.eventstore_url)
        source_id = _require_non_blank(args.source_id, field="source-id")
        repo_ref = _validate_repo_ref(args.repo_ref)
    except ValueError as exc:
        print(f"Invalid argument: {exc}", file=sys.stderr)
        return 2

    try:
        passed = _parse_bool(args.passed)
    except ValueError as exc:
        print(f"Invalid --passed value: {exc}", file=sys.stderr)
        return 2

    try:
        commit_sha = _validate_commit_sha(args.commit_sha)
    except ValueError as exc:
        print(f"Invalid argument: {exc}", file=sys.stderr)
        return 2

    branch = args.branch.strip()
    test_output = _read_text(args.test_output_file, limit=12000)
    build_log = _read_text(args.build_log_file, limit=12000)

    # Register CI source idempotently.
    source_payload = {"id": source_id, "kind": "ci", "metadata": {"producer": "gitea-runner"}}
    source_code, source_content = _request_json("POST", f"{base}/sources", source_payload)
    if source_code not in {200, 201, 409}:
        print(f"Failed to register source: status={source_code} body={source_content}", file=sys.stderr)
        return 1

    event_payload = {
        "source_id": source_id,
        "type": args.event_type,
        "data": {
            "passed": passed,
            "branch": branch,
            "repo_ref": repo_ref,
            "commit_sha": commit_sha,
            "test_output": test_output,
            "build_log": build_log or test_output,
        },
    }
    event_code, event_content = _request_json("POST", f"{base}/events", event_payload)
    if event_code not in {200, 201}:
        print(f"Failed to emit {args.event_type}: status={event_code} body={event_content}", file=sys.stderr)
        return 1

    print(f"{args.event_type} emitted: passed={passed} repo_ref={repo_ref} commit_sha={commit_sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
