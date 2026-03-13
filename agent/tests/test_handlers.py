from __future__ import annotations

from collections.abc import Set
from types import SimpleNamespace
from unittest.mock import MagicMock

from agent.handlers.ci_result import CIResultHandler
from agent.handlers.default import DefaultHandler
from agent.handlers.supervisor_checkpoint import (
    SupervisorCheckpointHandler,
    _set_sort_key,
    _sorted_set_prefix,
)
from agent.handlers.supervisor_started import SupervisorStartedHandler


class _ComparableValue:
    def __init__(self, label: str):
        self.label = label

    def __str__(self) -> str:
        return self.label


def test_sorted_set_prefix_returns_full_sorted_set_when_within_limit():
    values = {_ComparableValue("b"), _ComparableValue("a")}

    items, truncated = _sorted_set_prefix(values, limit=10)

    assert [str(v) for v in items] == ["a", "b"]
    assert truncated is False


def test_sorted_set_prefix_returns_stable_prefix_without_full_sort():
    values = {_ComparableValue("c"), _ComparableValue("a"), _ComparableValue("b")}

    items, truncated = _sorted_set_prefix(values, limit=2)

    assert [str(v) for v in items] == ["a", "b"]
    assert truncated is True


def test_sorted_set_prefix_handles_broken_len_for_set_like_container():
    class BrokenLenSet(set):
        def __len__(self):
            raise RuntimeError("len boom")

    values = BrokenLenSet([_ComparableValue("c"), _ComparableValue("a"), _ComparableValue("b")])

    items, truncated = _sorted_set_prefix(values, limit=2)

    assert [str(v) for v in items] == ["a", "b"]
    assert truncated is True


def test_sorted_set_prefix_short_circuits_iteration_when_limit_zero_and_len_reports_more():
    class ExplodingIterSet(set):
        def __iter__(self):
            raise RuntimeError("iterator should not be touched")

    values = ExplodingIterSet([_ComparableValue("a")])

    items, truncated = _sorted_set_prefix(values, limit=0)

    assert items == []
    assert truncated is True


def test_sorted_set_prefix_avoids_iteration_when_limit_zero_and_len_is_broken():
    class BrokenLenExplodingIterSet(set):
        def __len__(self):
            raise RuntimeError("len boom")

        def __iter__(self):
            raise RuntimeError("iterator should not be touched")

    values = BrokenLenExplodingIterSet([_ComparableValue("a")])

    items, truncated = _sorted_set_prefix(values, limit=0)

    assert items == []
    assert truncated is False


def test_supervisor_checkpoint_handler_wraps_timeline_with_continuation_intro():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-1",
        data={
            "action": "continue_dispatch",
            "startup_id": "startup-123",
            "last_job_status": "job_succeeded",
            "last_job_exit_ts": "2026-03-07T13:39:23.833573Z",
            "active_generation": 0,
            "consecutive_failures": 0,
            "idle_seconds": 178,
            "active_job_ids": [],
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    client.query.assert_called_once_with(limit=handler.LIMIT, order="asc")
    assert len(messages) == 1
    assert messages[0]["role"] == "user"

    content = messages[0]["content"]
    assert content.startswith("## Continuation Wakeup")
    assert "### Checkpoint Status" in content
    assert "- action: `continue_dispatch`" in content
    assert "- startup_id: `startup-123`" in content
    assert "- last_job_status: `job_succeeded`" in content
    assert "- last_job_exit_ts: `2026-03-07T13:39:23.833573Z`" in content
    assert "- active_generation: `0`" in content
    assert "- consecutive_failures: `0`" in content
    assert "- idle_seconds: `178`" in content
    assert "- active_job_ids: `0`" in content
    assert "## Event Timeline" in content
    assert "type: `supervisor_checkpoint`" in content
    assert "continue_dispatch" in content


def test_supervisor_checkpoint_handler_reports_null_trigger_data_explicitly():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-2",
        data=None,
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert content.startswith("## Continuation Wakeup")
    assert "### Checkpoint Status" in content
    assert "- checkpoint_data: `(null)`" in content
    assert "## Event Timeline" in content


def test_supervisor_checkpoint_handler_reports_null_and_empty_status_fields_explicitly():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-2b",
        data={
            "action": None,
            "startup_id": " \n\t ",
            "last_job_status": None,
            "last_job_exit_ts": "",
            "active_generation": None,
            "consecutive_failures": "",
            "idle_seconds": None,
            "active_job_ids": None,
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "### Checkpoint Status" in content
    assert "- action: `(null)`" in content
    assert "- startup_id: `(empty)`" in content
    assert "- last_job_status: `(null)`" in content
    assert "- last_job_exit_ts: `(empty)`" in content
    assert "- active_generation: `(null)`" in content
    assert "- consecutive_failures: `(empty)`" in content
    assert "- idle_seconds: `(null)`" in content
    assert "- active_job_ids: `(null)`" in content


def test_supervisor_checkpoint_handler_reports_missing_status_fields_explicitly():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-2c",
        data={
            "action": "continue_dispatch",
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "### Checkpoint Status" in content
    assert "- action: `continue_dispatch`" in content
    assert "- startup_id: `(missing)`" in content
    assert "- last_job_status: `(missing)`" in content
    assert "- last_job_exit_ts: `(missing)`" in content
    assert "- active_generation: `(missing)`" in content
    assert "- consecutive_failures: `(missing)`" in content
    assert "- idle_seconds: `(missing)`" in content
    assert "- active_job_ids: `(missing)`" in content


def test_supervisor_checkpoint_handler_reports_active_job_ids_type_when_not_list():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-3",
        data={
            "action": "continue_dispatch",
            "active_job_ids": "job-123",
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "### Checkpoint Status" in content
    assert "- action: `continue_dispatch`" in content
    assert "- active_job_ids:" not in content
    assert "- active_job_ids_type: `str`" in content


def test_supervisor_checkpoint_handler_formats_active_job_ids_preview_when_tuple():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-3b",
        data={
            "active_job_ids": ("job-a", "job-b"),
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids: `2` (`job-a`, `job-b`)" in content


def test_supervisor_checkpoint_handler_formats_active_job_ids_preview_when_range_sequence():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-3c",
        data={
            "active_job_ids": range(3),
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids: `3` (`0`, `1`, `2`)" in content


def test_supervisor_checkpoint_handler_formats_active_job_ids_preview_when_generator_iterable():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-3c-gen",
        data={
            "active_job_ids": (f"job-{i}" for i in range(3)),
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids: `3` (`job-0`, `job-1`, `job-2`)" in content


def test_supervisor_checkpoint_handler_formats_active_job_ids_preview_when_set_collection():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-3d",
        data={
            "active_job_ids": {"job-a", "job-b"},
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids: `2` (" in content
    assert "`job-a`" in content
    assert "`job-b`" in content
    assert "- active_job_ids_type:" not in content


def test_supervisor_checkpoint_handler_sorts_set_active_job_ids_preview_stably():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-3e",
        data={
            "active_job_ids": {"job-c", "job-a", "job-b"},
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids: `3` (`job-a`, `job-b`, `job-c`)" in content


def test_supervisor_checkpoint_handler_reports_active_job_ids_type_when_mapping():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-3e",
        data={
            "active_job_ids": {"job-a": "running"},
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids:" not in content
    assert "- active_job_ids_type: `dict`" in content


def test_supervisor_checkpoint_handler_sanitizes_active_job_ids_type_markdown_values():
    class WeirdTypeNameActiveJobs:
        pass

    WeirdTypeNameActiveJobs.__name__ = "weird`type\nname"

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-3e-type",
        data={
            "active_job_ids": WeirdTypeNameActiveJobs(),
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids_type: `weird'type name`" in content


def test_supervisor_checkpoint_handler_reports_active_job_ids_error_when_iterable_raises():
    class BrokenIterable:
        def __iter__(self):
            raise RuntimeError("iterator boom")

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-3f",
        data={
            "active_job_ids": BrokenIterable(),
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids:" not in content
    assert "- active_job_ids_type: `BrokenIterable`" in content
    assert "- active_job_ids_error: `iterator boom`" in content


def test_supervisor_checkpoint_handler_reports_active_job_ids_error_when_iteration_breaks_mid_stream():
    class MidStreamBrokenIterable:
        def __iter__(self):
            yield "job-a"
            raise RuntimeError("mid-stream boom")

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-3f-mid",
        data={
            "active_job_ids": MidStreamBrokenIterable(),
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids: `1` (`job-a`)" in content
    assert "- active_job_ids_type: `MidStreamBrokenIterable`" in content
    assert "- active_job_ids_error: `mid-stream boom`" in content


def test_supervisor_checkpoint_handler_reports_active_job_ids_error_when_set_iteration_raises():
    class BrokenSet(Set[object]):
        def __contains__(self, value: object) -> bool:
            return False

        def __len__(self) -> int:
            return 1

        def __iter__(self):
            raise RuntimeError("set iterator boom")

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-3f-set",
        data={
            "active_job_ids": BrokenSet(),
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids:" not in content
    assert "- active_job_ids_type: `BrokenSet`" in content
    assert "- active_job_ids_error: `set iterator boom`" in content


def test_supervisor_checkpoint_handler_formats_active_job_ids_preview_when_non_empty():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-4",
        data={
            "action": "continue_dispatch",
            "active_job_ids": ["job-a", "job-b", "job-c", "job-d"],
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids: `4` (`job-a`, `job-b`, `job-c`, +1 more)" in content


def test_supervisor_checkpoint_handler_handles_non_mapping_data():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-5",
        data="unexpected-payload",
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert content.startswith("## Continuation Wakeup")
    assert "### Checkpoint Status" in content
    assert "- checkpoint_data_type: `str`" in content
    assert "- checkpoint_data: `unexpected-payload`" in content
    assert "## Event Timeline" in content


def test_supervisor_checkpoint_handler_sanitizes_non_mapping_data_type_name_markdown_values():
    class WeirdTypeNamePayload:
        pass

    WeirdTypeNamePayload.__name__ = "weird`type\nname"

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-5a",
        data=WeirdTypeNamePayload(),
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- checkpoint_data_type: `weird'type name`" in content



def test_supervisor_checkpoint_handler_reports_non_mapping_data_preview_empty_when_blank_after_sanitization():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-5b",
        data="  \n\t  ",
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- checkpoint_data_type: `str`" in content
    assert "- checkpoint_data: `(empty)`" in content


def test_supervisor_checkpoint_handler_sanitizes_markdown_inline_values():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-6",
        data={
            "action": "continue\nwith newline",
            "startup_id": "id-with-`backticks`",
            "idle_seconds": "120`\nnext",
            "active_job_ids": ["job-1\nnext", "job-2`quoted`"],
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- action: `continue with newline`" in content
    assert "- startup_id: `id-with-'backticks'`" in content
    assert "- idle_seconds: `120' next`" in content
    assert "- active_job_ids: `2` (`job-1 next`, `job-2'quoted'`)" in content


def test_supervisor_checkpoint_handler_normalizes_extra_whitespace():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-7",
        data={
            "action": "  continue\t\t dispatch  ",
            "startup_id": "  startup-123\r\n",
            "active_job_ids": ["  job-a\t", "job-b\r\nnext  "],
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- action: `continue dispatch`" in content
    assert "- startup_id: `startup-123`" in content
    assert "- active_job_ids: `2` (`job-a`, `job-b next`)" in content


def test_supervisor_checkpoint_handler_truncates_long_active_job_ids_preview_items():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-8",
        data={
            "active_job_ids": [
                "j" * 100,
                "k" * 50,
            ],
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids: `2`" in content
    assert f"`{'j' * 37}...`" in content
    assert f"`{'k' * 37}...`" in content


def test_supervisor_checkpoint_handler_truncates_long_status_values():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-9",
        data={
            "action": "a" * 130,
            "startup_id": "s" * 121,
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert f"- action: `{'a' * 117}...`" in content
    assert f"- startup_id: `{'s' * 117}...`" in content


def test_supervisor_checkpoint_handler_caps_large_active_job_ids_iterables():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-9b",
        data={
            "active_job_ids": range(2000),
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids: `1000+` (`0`, `1`, `2`, +997 more)" in content


def test_supervisor_checkpoint_handler_caps_large_active_job_ids_sets():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-9c",
        data={
            "active_job_ids": {f"job-{i:04d}" for i in range(2000)},
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids: `1000+` (`job-0000`, `job-0001`, `job-0002`, +997 more)" in content


def test_supervisor_checkpoint_handler_handles_set_members_with_unstringifiable_values():
    class BadStr:
        def __str__(self):
            raise RuntimeError("cannot stringify")

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-9d",
        data={
            "active_job_ids": {BadStr(), "job-a"},
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids: `2` (" in content
    assert "`job-a`" in content
    assert "`<BadStr str-error: cannot stringify>`" in content


def test_supervisor_checkpoint_handler_survives_unstringifiable_status_values():

    class BadStr:
        def __str__(self):
            raise RuntimeError("cannot stringify")

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-10",
        data={
            "action": BadStr(),
            "active_job_ids": [BadStr()],
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- action: `<BadStr str-error: cannot stringify>`" in content
    assert "- active_job_ids: `1` (`<BadStr str-error: cannot stringify>`)" in content


def test_supervisor_checkpoint_handler_survives_unstringifiable_exception_from_bad_str():
    class BadExc(Exception):
        def __str__(self):
            raise RuntimeError("cannot stringify exception")

    class BadStrWithBadExc:
        def __str__(self):
            raise BadExc()

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-10b",
        data={
            "action": BadStrWithBadExc(),
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- action: `<BadStrWithBadExc str-error: BadExc>`" in content


def test_supervisor_checkpoint_handler_marks_truncation_for_under_yielding_sized_iterable():
    class UnderYieldingSizedIterable:
        def __len__(self):
            return 5000

        def __iter__(self):
            # Intentionally yields fewer than reported by __len__.
            return iter(["job-a", "job-b"])

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-10c",
        data={
            "active_job_ids": UnderYieldingSizedIterable(),
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids: `2+` (`job-a`, `job-b`)" in content


def test_supervisor_checkpoint_handler_tolerates_sized_active_job_ids_with_broken_len():
    class BrokenLenSizedIterable:
        def __len__(self):
            raise RuntimeError("len boom")

        def __iter__(self):
            return iter(["job-a", "job-b"])

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-10d",
        data={
            "active_job_ids": BrokenLenSizedIterable(),
        },
    )

    handler = SupervisorCheckpointHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- active_job_ids: `2` (`job-a`, `job-b`)" in content


def test_supervisor_checkpoint_handler_treats_negative_max_active_job_ids_render_as_zero_width():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-10e",
        data={
            "active_job_ids": ["job-a"],
        },
    )

    handler = SupervisorCheckpointHandler()
    from agent.handlers import supervisor_checkpoint as checkpoint_module

    original_limit = checkpoint_module.MAX_ACTIVE_JOB_IDS_RENDER
    checkpoint_module.MAX_ACTIVE_JOB_IDS_RENDER = -1
    try:
        messages = handler.query_context(client, trigger)
    finally:
        checkpoint_module.MAX_ACTIVE_JOB_IDS_RENDER = original_limit

    content = messages[0]["content"]
    assert "- active_job_ids: `0+`" in content


def test_supervisor_checkpoint_handler_treats_negative_max_active_job_ids_render_as_zero_width_for_sets():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-10f",
        data={
            "active_job_ids": {"job-a", "job-b"},
        },
    )

    handler = SupervisorCheckpointHandler()
    from agent.handlers import supervisor_checkpoint as checkpoint_module

    original_limit = checkpoint_module.MAX_ACTIVE_JOB_IDS_RENDER
    checkpoint_module.MAX_ACTIVE_JOB_IDS_RENDER = -1
    try:
        messages = handler.query_context(client, trigger)
    finally:
        checkpoint_module.MAX_ACTIVE_JOB_IDS_RENDER = original_limit

    content = messages[0]["content"]
    assert "- active_job_ids: `0+`" in content


def test_supervisor_checkpoint_handler_short_circuits_non_set_sized_iterable_when_zero_width():
    class ExplodingIterSizedIterable:
        def __len__(self):
            return 2

        def __iter__(self):
            raise RuntimeError("iterator should not be touched")

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-10g",
        data={
            "active_job_ids": ExplodingIterSizedIterable(),
        },
    )

    handler = SupervisorCheckpointHandler()
    from agent.handlers import supervisor_checkpoint as checkpoint_module

    original_limit = checkpoint_module.MAX_ACTIVE_JOB_IDS_RENDER
    checkpoint_module.MAX_ACTIVE_JOB_IDS_RENDER = 0
    try:
        messages = handler.query_context(client, trigger)
    finally:
        checkpoint_module.MAX_ACTIVE_JOB_IDS_RENDER = original_limit

    content = messages[0]["content"]
    assert "- active_job_ids: `0+`" in content
    assert "- active_job_ids_type:" not in content
    assert "- active_job_ids_error:" not in content


def test_supervisor_checkpoint_handler_avoids_iteration_when_zero_width_and_sized_len_is_broken():
    class BrokenLenExplodingIterSizedIterable:
        def __len__(self):
            raise RuntimeError("len boom")

        def __iter__(self):
            raise RuntimeError("iterator should not be touched")

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-10h",
        data={
            "active_job_ids": BrokenLenExplodingIterSizedIterable(),
        },
    )

    handler = SupervisorCheckpointHandler()
    from agent.handlers import supervisor_checkpoint as checkpoint_module

    original_limit = checkpoint_module.MAX_ACTIVE_JOB_IDS_RENDER
    checkpoint_module.MAX_ACTIVE_JOB_IDS_RENDER = 0
    try:
        messages = handler.query_context(client, trigger)
    finally:
        checkpoint_module.MAX_ACTIVE_JOB_IDS_RENDER = original_limit

    content = messages[0]["content"]
    assert "- active_job_ids: `0`" in content
    assert "- active_job_ids_type:" not in content
    assert "- active_job_ids_error:" not in content


def test_supervisor_checkpoint_handler_avoids_iteration_when_zero_width_and_unsized_iterable():
    class ExplodingIterUnsizedIterable:
        def __iter__(self):
            raise RuntimeError("iterator should not be touched")

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_checkpoint",
        id="evt-checkpoint-10i",
        data={
            "active_job_ids": ExplodingIterUnsizedIterable(),
        },
    )

    handler = SupervisorCheckpointHandler()
    from agent.handlers import supervisor_checkpoint as checkpoint_module

    original_limit = checkpoint_module.MAX_ACTIVE_JOB_IDS_RENDER
    checkpoint_module.MAX_ACTIVE_JOB_IDS_RENDER = 0
    try:
        messages = handler.query_context(client, trigger)
    finally:
        checkpoint_module.MAX_ACTIVE_JOB_IDS_RENDER = original_limit

    content = messages[0]["content"]
    assert "- active_job_ids: `0`" in content
    assert "- active_job_ids_type:" not in content
    assert "- active_job_ids_error:" not in content


def test_set_sort_key_ignores_preview_truncation_boundaries():
    values = [
        "a" * 130 + "z",
        "a" * 130 + "a",
        "a" * 130 + "m",
    ]

    ordered = sorted(values, key=_set_sort_key)

    assert ordered == [
        "a" * 130 + "a",
        "a" * 130 + "m",
        "a" * 130 + "z",
    ]


class _SameStringDifferentRepr:
    def __init__(self, label: str):
        self.label = label

    def __str__(self) -> str:
        return "duplicate"

    def __repr__(self) -> str:
        return f"_SameStringDifferentRepr({self.label!r})"


def test_set_sort_key_breaks_ties_with_repr_for_identical_stringified_values():
    values = {
        _SameStringDifferentRepr("b"),
        _SameStringDifferentRepr("a"),
    }

    ordered = sorted(values, key=_set_sort_key)

    assert [value.label for value in ordered] == ["a", "b"]


def test_sorted_set_prefix_preserves_tie_break_determinism_when_truncated():
    values = {
        _SameStringDifferentRepr("c"),
        _SameStringDifferentRepr("b"),
        _SameStringDifferentRepr("a"),
    }

    items, truncated = _sorted_set_prefix(values, limit=2)

    assert [value.label for value in items] == ["a", "b"]
    assert truncated is True


class _BrokenReprSameString:
    def __init__(self, label: str):
        self.label = label

    def __str__(self) -> str:
        return "duplicate"

    def __repr__(self) -> str:
        raise RuntimeError("broken repr")



def test_set_sort_key_breaks_ties_when_repr_fails_using_object_state():
    values = {
        _BrokenReprSameString("b"),
        _BrokenReprSameString("a"),
    }

    ordered = sorted(values, key=_set_sort_key)

    assert [value.label for value in ordered] == ["a", "b"]



def test_sorted_set_prefix_keeps_deterministic_order_when_repr_fails_and_truncated():
    values = {
        _BrokenReprSameString("c"),
        _BrokenReprSameString("b"),
        _BrokenReprSameString("a"),
    }

    items, truncated = _sorted_set_prefix(values, limit=2)

    assert [value.label for value in items] == ["a", "b"]
    assert truncated is True


class _BrokenReprSlotsSameString:
    __slots__ = ("label",)

    def __init__(self, label: str):
        self.label = label

    def __str__(self) -> str:
        return "duplicate"

    def __repr__(self) -> str:
        raise RuntimeError("broken repr")


class _BrokenReprPrivateSlotsSameString:
    __slots__ = ("__label",)

    def __init__(self, label: str):
        self.__label = label

    @property
    def label(self) -> str:
        return self.__label

    def __str__(self) -> str:
        return "duplicate"

    def __repr__(self) -> str:
        raise RuntimeError("broken repr")


class _BrokenReprDictAndSlotsSameString:
    __slots__ = ("__dict__", "slot_label")

    def __init__(self, slot_label: str, dict_label: str):
        self.slot_label = slot_label
        self.dict_label = dict_label

    @property
    def label(self) -> str:
        return f"{self.dict_label}:{self.slot_label}"

    def __str__(self) -> str:
        return "duplicate"

    def __repr__(self) -> str:
        raise RuntimeError("broken repr")


def test_set_sort_key_breaks_ties_when_repr_fails_using_slots_state():
    values = {
        _BrokenReprSlotsSameString("b"),
        _BrokenReprSlotsSameString("a"),
    }

    ordered = sorted(values, key=_set_sort_key)

    assert [value.label for value in ordered] == ["a", "b"]


def test_sorted_set_prefix_keeps_deterministic_order_when_slots_repr_fails_and_truncated():
    values = {
        _BrokenReprSlotsSameString("c"),
        _BrokenReprSlotsSameString("b"),
        _BrokenReprSlotsSameString("a"),
    }

    items, truncated = _sorted_set_prefix(values, limit=2)

    assert [value.label for value in items] == ["a", "b"]
    assert truncated is True


def test_set_sort_key_breaks_ties_when_repr_fails_using_private_slots_state():
    values = {
        _BrokenReprPrivateSlotsSameString("b"),
        _BrokenReprPrivateSlotsSameString("a"),
    }

    ordered = sorted(values, key=_set_sort_key)

    assert [value.label for value in ordered] == ["a", "b"]


def test_sorted_set_prefix_keeps_deterministic_order_when_private_slots_repr_fails_and_truncated():
    values = {
        _BrokenReprPrivateSlotsSameString("c"),
        _BrokenReprPrivateSlotsSameString("b"),
        _BrokenReprPrivateSlotsSameString("a"),
    }

    items, truncated = _sorted_set_prefix(values, limit=2)

    assert [value.label for value in items] == ["a", "b"]
    assert truncated is True


def test_set_sort_key_breaks_ties_when_repr_fails_using_dict_and_slots_state():
    values = {
        _BrokenReprDictAndSlotsSameString("b", "same"),
        _BrokenReprDictAndSlotsSameString("a", "same"),
    }

    ordered = sorted(values, key=_set_sort_key)

    assert [value.label for value in ordered] == ["same:a", "same:b"]


def test_set_sort_key_breaks_ties_when_repr_fails_using_dict_state_then_slots_state():
    values = {
        _BrokenReprDictAndSlotsSameString("a", "b"),
        _BrokenReprDictAndSlotsSameString("b", "a"),
    }

    ordered = sorted(values, key=_set_sort_key)

    assert [value.label for value in ordered] == ["a:b", "b:a"]


def test_ci_result_handler_normalizes_whitespace_around_trigger_type_for_succession_mode():
    client = MagicMock()
    trigger = SimpleNamespace(
        type="  tag_ci_result\n",
        data={
            "passed": True,
            "branch": "master",
            "repo_ref": "refs/tags/gen-1-anchor",
            "commit_sha": "abc123",
            "test_output": "",
            "build_log": "",
        },
    )

    handler = CIResultHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "## CI Result (tag_ci_result)" in content
    assert "## Your Task (Succession Evaluation)" in content


def test_default_handler_includes_falsy_event_data_and_trigger_data():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={},
        ),
        SimpleNamespace(
            ts="2026-03-07T13:17:36Z",
            type="counter",
            data=0,
        ),
    ]
    trigger = SimpleNamespace(
        type="genesis",
        id="evt-default-1",
        data=False,
    )

    handler = DefaultHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "[13:17:35] job_started {}" in content
    assert "[13:17:36] counter 0" in content
    assert "type: `genesis`" in content
    assert "id: `evt-default-1`" in content
    assert "```json\nfalse\n```" in content


def test_default_handler_survives_unstringifiable_event_timestamp():
    class BadTs:
        def __str__(self):
            raise RuntimeError("cannot stringify")

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts=BadTs(),
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="genesis",
        id="evt-default-2",
        data=None,
    )

    handler = DefaultHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "[<BadTs str-error: cannot stringify>] job_started" in content


def test_default_handler_sanitizes_trigger_metadata_and_event_type_markdown_values():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job\nstarted`weird`",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="genesis\nphase",
        id="evt-`default`-3",
        data=None,
    )

    handler = DefaultHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "[13:17:35] job started'weird'" in content
    assert "type: `genesis phase`" in content
    assert "id: `evt-'default'-3`" in content


def test_default_handler_survives_unserializable_event_data_with_broken_repr():
    class BadRepr:
        def __repr__(self):
            raise RuntimeError("cannot repr")

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data=BadRepr(),
        )
    ]
    trigger = SimpleNamespace(
        type="genesis",
        id="evt-default-2b",
        data=None,
    )

    handler = DefaultHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "job_started \"<BadRepr repr-error: cannot repr>\"" in content


def test_supervisor_started_handler_wraps_timeline_with_startup_intro():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_started",
        id="evt-supervisor-started-1",
        data={"startup_id": "startup-xyz"},
    )

    handler = SupervisorStartedHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert content.startswith("## Supervisor Startup Wakeup")
    assert "### Startup Status" in content
    assert "- startup_id: `startup-xyz`" in content
    assert "## Event Timeline" in content
    assert "type: `supervisor_started`" in content


def test_supervisor_started_handler_sanitizes_status_markdown_values():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_started",
        id="evt-supervisor-started-1b",
        data={"startup_id": "  start-`id`\nnext  "},
    )

    handler = SupervisorStartedHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- startup_id: `start-'id' next`" in content


def test_supervisor_started_handler_handles_non_mapping_data():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_started",
        id="evt-supervisor-started-2",
        data="unexpected",
    )

    handler = SupervisorStartedHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert content.startswith("## Supervisor Startup Wakeup")
    assert "### Startup Status" in content
    assert "- startup_data_type: `str`" in content
    assert "- startup_data: `unexpected`" in content
    assert "## Event Timeline" in content


def test_supervisor_started_handler_reports_null_trigger_data_explicitly():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_started",
        id="evt-supervisor-started-2a",
        data=None,
    )

    handler = SupervisorStartedHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert content.startswith("## Supervisor Startup Wakeup")
    assert "### Startup Status" in content
    assert "- startup_data: `(null)`" in content
    assert "## Event Timeline" in content


def test_supervisor_started_handler_reports_missing_startup_id_when_data_mapping_present():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_started",
        id="evt-supervisor-started-2b",
        data={},
    )

    handler = SupervisorStartedHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "### Startup Status" in content
    assert "- startup_id: `(missing)`" in content


def test_supervisor_started_handler_reports_null_startup_id_when_explicitly_null():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_started",
        id="evt-supervisor-started-2c",
        data={"startup_id": None},
    )

    handler = SupervisorStartedHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "### Startup Status" in content
    assert "- startup_id: `(null)`" in content


def test_supervisor_started_handler_reports_empty_startup_id_when_blank_after_sanitization():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_started",
        id="evt-supervisor-started-2d",
        data={"startup_id": "  \n\t  "},
    )

    handler = SupervisorStartedHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "### Startup Status" in content
    assert "- startup_id: `(empty)`" in content

def test_supervisor_started_handler_survives_unstringifiable_startup_id():
    class BadStr:
        def __str__(self):
            raise RuntimeError("cannot stringify")

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_started",
        id="evt-supervisor-started-3",
        data={"startup_id": BadStr()},
    )

    handler = SupervisorStartedHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- startup_id: `<BadStr str-error: cannot stringify>`" in content


def test_supervisor_started_handler_survives_unstringifiable_exception_from_bad_startup_id():
    class BadExc(Exception):
        def __str__(self):
            raise RuntimeError("cannot stringify exception")

    class BadStrWithBadExc:
        def __str__(self):
            raise BadExc()

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_started",
        id="evt-supervisor-started-3b",
        data={"startup_id": BadStrWithBadExc()},
    )

    handler = SupervisorStartedHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- startup_id: `<BadStrWithBadExc str-error: BadExc>`" in content


def test_supervisor_started_handler_sanitizes_non_mapping_data_type_name_markdown_values():
    class WeirdTypeNamePayload:
        pass

    WeirdTypeNamePayload.__name__ = "weird`type\nname"

    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_started",
        id="evt-supervisor-started-3c-type",
        data=WeirdTypeNamePayload(),
    )

    handler = SupervisorStartedHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- startup_data_type: `weird'type name`" in content



def test_supervisor_started_handler_reports_non_mapping_data_preview_empty_when_blank_after_sanitization():
    client = MagicMock()
    client.query.return_value = [
        SimpleNamespace(
            ts="2026-03-07T13:17:35Z",
            type="job_started",
            data={"job_id": "job-1"},
        )
    ]
    trigger = SimpleNamespace(
        type="supervisor_started",
        id="evt-supervisor-started-3c",
        data="  \n\t  ",
    )

    handler = SupervisorStartedHandler()
    messages = handler.query_context(client, trigger)

    content = messages[0]["content"]
    assert "- startup_data_type: `str`" in content
    assert "- startup_data: `(empty)`" in content
