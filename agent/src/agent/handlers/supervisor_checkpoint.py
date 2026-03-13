"""Continuation handler for supervisor checkpoints."""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Set, Sized
from heapq import nsmallest

from ..router import register
from .default import DefaultHandler
from .rendering import inline_text as _inline


MAX_ACTIVE_JOB_IDS_RENDER = 1000


def _sorted_set_prefix(values: Set[object], *, limit: int) -> tuple[list[object], bool]:
    """Return at most ``limit`` smallest set members (by stable key), plus truncation flag.

    Uses ``heapq.nsmallest`` to avoid sorting the full set when only a prefix is needed
    for preview rendering.
    """
    safe_limit = max(0, limit)

    # For zero-width previews, never touch iterators. If ``len`` works, preserve
    # truncation signal; otherwise fall back to a conservative non-truncated empty
    # preview rather than probing potentially hostile iteration.
    if safe_limit == 0:
        try:
            return [], len(values) > 0
        except Exception:
            return [], False

    # Fast path for normal sets where ``len`` is cheap and reliable.
    try:
        size = len(values)
        if size <= safe_limit:
            return sorted(values, key=_set_sort_key), False
    except Exception:
        # Defensive fallback for hostile/custom set-like containers with broken ``__len__``.
        pass

    sampled = nsmallest(safe_limit + 1, iter(values), key=_set_sort_key)
    if len(sampled) > safe_limit:
        return sampled[:safe_limit], True
    return sampled, False



def _safe_repr(value: object) -> str:
    """Exception-safe repr text for deterministic tie-breaking in sort keys."""
    try:
        return _inline(repr(value), max_len=None)
    except Exception as exc:  # defensive: hostile/custom __repr__
        # Best-effort stable fallback: use object state when available so ties remain
        # deterministic even for custom objects with broken __repr__.
        try:
            state_text = ""
            state = getattr(value, "__dict__", None)
            if isinstance(state, Mapping) and state:
                state_text = ", ".join(
                    f"{_inline(key, max_len=None)}={_inline(val, max_len=None)}"
                    for key, val in sorted(state.items(), key=lambda item: _inline(item[0], max_len=None))
                )

            # Some objects use slots (sometimes together with __dict__); include slot
            # state to preserve deterministic ordering across identical string values.
            slot_text = ""
            slot_names: set[str] = set()
            for cls in type(value).mro():
                cls_slots = cls.__dict__.get("__slots__")
                if cls_slots is None:
                    continue

                if isinstance(cls_slots, str):
                    raw_slots = [cls_slots]
                else:
                    raw_slots = [slot for slot in cls_slots if isinstance(slot, str)]

                for slot in raw_slots:
                    if slot in {"__dict__", "__weakref__"}:
                        continue

                    # Preserve Python's name-mangling for private slots (e.g. __x ->
                    # _Class__x); without this getattr misses valid slot attributes.
                    if slot.startswith("__") and not slot.endswith("__"):
                        mangled = f"_{cls.__name__.lstrip('_')}{slot}"
                        slot_names.add(mangled)
                    else:
                        slot_names.add(slot)

            if slot_names:
                slot_items: list[tuple[str, object]] = []
                for slot in sorted(slot_names):
                    try:
                        slot_items.append((slot, getattr(value, slot)))
                    except Exception:
                        # Skip inaccessible/unset slots; remaining slot state is still
                        # useful for deterministic tie-breaking.
                        continue
                if slot_items:
                    slot_text = ", ".join(
                        f"{_inline(name, max_len=None)}={_inline(val, max_len=None)}"
                        for name, val in slot_items
                    )

            if state_text and slot_text:
                return f"<{type(value).__name__} state: {state_text}; slots: {slot_text}>"
            if state_text:
                return f"<{type(value).__name__} state: {state_text}>"
            if slot_text:
                return f"<{type(value).__name__} slots: {slot_text}>"
        except Exception:
            pass

        try:
            exc_text = str(exc)
        except Exception:
            exc_text = type(exc).__name__
        return f"<{type(value).__name__} repr-error: {exc_text}>"


def _set_sort_key(value: object) -> tuple[str, str, str]:
    """Stable, exception-safe sort key for set members used in status previews."""
    return (type(value).__name__, _inline(value, max_len=None), _safe_repr(value))


def _collect_non_set_iterable_items(
    values: Iterable[object], *, limit: int
) -> tuple[list[object], bool, Exception | None]:
    """Collect up to ``limit`` iterable items without risking unbounded materialization.

    Returns ``(items, truncated, iteration_error)`` where:
    - ``truncated`` indicates there are additional items beyond ``limit``.
    - ``iteration_error`` captures iterator failures that happen mid-collection.
    """
    safe_limit = max(0, limit)

    # For zero-width previews, avoid touching potentially side-effectful/broken
    # iterators entirely. For sized iterables, we can still expose truncation info
    # from ``len`` without consuming iterator state.
    if safe_limit == 0:
        if isinstance(values, Sized):
            try:
                return [], len(values) > 0, None
            except Exception:
                # Fall back to conservative non-truncated rendering instead of
                # poking a potentially hostile iterator just to infer emptiness.
                return [], False, None
        return [], False, None

    sampled: list[object] = []
    iteration_error: Exception | None = None
    iterator = iter(values)
    for _ in range(safe_limit + 1):
        try:
            sampled.append(next(iterator))
        except StopIteration:
            break
        except Exception as exc:  # defensive: malformed/custom iterables
            iteration_error = exc
            break

    if len(sampled) > safe_limit:
        return sampled[:safe_limit], True, iteration_error

    # If the iterable is also sized, trust its length so we can mark truncation
    # for inconsistent/custom iterables that under-yield despite reporting more.
    if isinstance(values, Sized):
        try:
            return sampled, len(values) > len(sampled), iteration_error
        except Exception:
            pass

    return sampled, False, iteration_error


@register("supervisor_checkpoint")
class SupervisorCheckpointHandler(DefaultHandler):
    """Continue inherited work after a supervisor checkpoint-triggered wakeup."""

    def query_context(self, client, trigger):
        base_messages = super().query_context(client, trigger)
        timeline_message = base_messages[0]["content"] if base_messages else ""

        raw_data = trigger.data
        data = raw_data if isinstance(raw_data, Mapping) else {}

        action = data.get("action")
        startup_id = data.get("startup_id")
        last_job_status = data.get("last_job_status")
        last_job_exit_ts = data.get("last_job_exit_ts")
        active_generation = data.get("active_generation")
        consecutive_failures = data.get("consecutive_failures")
        idle_seconds = data.get("idle_seconds")

        action_text = _inline(action) if action is not None else ""
        startup_id_text = _inline(startup_id) if startup_id is not None else ""
        last_job_status_text = _inline(last_job_status) if last_job_status is not None else ""
        last_job_exit_ts_text = _inline(last_job_exit_ts) if last_job_exit_ts is not None else ""
        active_generation_text = _inline(active_generation) if active_generation is not None else ""
        consecutive_failures_text = _inline(consecutive_failures) if consecutive_failures is not None else ""
        idle_seconds_text = _inline(idle_seconds) if idle_seconds is not None else ""
        active_job_ids = data.get("active_job_ids")

        active_job_id_list: list[object] | None = None
        active_job_ids_type_text = ""
        active_job_ids_error_text = ""
        active_job_ids_truncated = False
        active_job_ids_iteration_error: Exception | None = None
        if isinstance(active_job_ids, Iterable) and not isinstance(
            active_job_ids, str | bytes | bytearray | Mapping
        ):
            try:
                if isinstance(active_job_ids, Set):
                    active_job_id_list, active_job_ids_truncated = _sorted_set_prefix(
                        active_job_ids,
                        limit=MAX_ACTIVE_JOB_IDS_RENDER,
                    )
                else:
                    (
                        active_job_id_list,
                        active_job_ids_truncated,
                        active_job_ids_iteration_error,
                    ) = _collect_non_set_iterable_items(
                        active_job_ids,
                        limit=MAX_ACTIVE_JOB_IDS_RENDER,
                    )
                    if active_job_ids_iteration_error is not None:
                        active_job_ids_type_text = _inline(type(active_job_ids).__name__)
                        active_job_ids_error_text = _inline(active_job_ids_iteration_error)
            except Exception as exc:  # defensive: malformed/custom iterables
                active_job_ids_type_text = _inline(type(active_job_ids).__name__)
                active_job_ids_error_text = _inline(exc)
        elif active_job_ids is not None:
            active_job_ids_type_text = _inline(type(active_job_ids).__name__)

        status_lines = []
        if isinstance(raw_data, Mapping):
            scalar_status_fields = (
                ("action", action, action_text),
                ("startup_id", startup_id, startup_id_text),
                ("last_job_status", last_job_status, last_job_status_text),
                ("last_job_exit_ts", last_job_exit_ts, last_job_exit_ts_text),
                ("active_generation", active_generation, active_generation_text),
                ("consecutive_failures", consecutive_failures, consecutive_failures_text),
                ("idle_seconds", idle_seconds, idle_seconds_text),
            )
            for field_name, field_value, field_text in scalar_status_fields:
                if field_name not in data:
                    status_lines.append(f"- {field_name}: `(missing)`")
                elif field_value is None:
                    status_lines.append(f"- {field_name}: `(null)`")
                elif field_text:
                    status_lines.append(f"- {field_name}: `{field_text}`")
                else:
                    status_lines.append(f"- {field_name}: `(empty)`")

            if "active_job_ids" not in data:
                status_lines.append("- active_job_ids: `(missing)`")
            elif active_job_ids is None:
                status_lines.append("- active_job_ids: `(null)`")

        if active_job_id_list is not None:
            if active_job_id_list:
                preview = ", ".join(
                    f"`{_inline(job_id, max_len=40)}`" for job_id in active_job_id_list[:3]
                )
                extra = len(active_job_id_list) - 3
                if extra > 0:
                    preview = f"{preview}, +{extra} more"
                count_text = f"{len(active_job_id_list)}+" if active_job_ids_truncated else str(len(active_job_id_list))
                status_lines.append(f"- active_job_ids: `{count_text}` ({preview})")
            else:
                status_lines.append("- active_job_ids: `0+`" if active_job_ids_truncated else "- active_job_ids: `0`")
        if active_job_ids_type_text:
            status_lines.append(f"- active_job_ids_type: `{active_job_ids_type_text}`")

        if active_job_ids_error_text:
            status_lines.append(f"- active_job_ids_error: `{active_job_ids_error_text}`")
        if raw_data is None:
            status_lines.append("- checkpoint_data: `(null)`")
        elif not isinstance(raw_data, Mapping):
            status_lines.append(f"- checkpoint_data_type: `{_inline(type(raw_data).__name__)}`")
            raw_preview = _inline(raw_data)
            if raw_preview:
                status_lines.append(f"- checkpoint_data: `{raw_preview}`")
            else:
                status_lines.append("- checkpoint_data: `(empty)`")

        status_block = "\n".join(status_lines)
        if status_block:
            status_block = f"\n\n### Checkpoint Status\n{status_block}"

        intro = (
            "## Continuation Wakeup\n\n"
            "You were resumed by a supervisor checkpoint because the system is continuing from inherited state. "
            "Inspect the persistent workspace, identify the most valuable unfinished thread, and continue it carefully."
            f"{status_block}\n\n"
            "Focus first on inheritable progress: preserve useful state, make a small verifiable improvement, "
            "and keep the workspace legible for the next run."
        )
        return [{"role": "user", "content": intro + "\n\n" + timeline_message}]
