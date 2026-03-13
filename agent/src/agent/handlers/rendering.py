"""Shared rendering helpers for handler prompt status blocks."""
from __future__ import annotations


def inline_text(value: object, *, max_len: int | None = 120) -> str:
    """Render compact markdown-safe inline text for status bullets.

    - Converts arbitrary objects via ``str()`` with defensive fallback when ``__str__`` fails.
    - Normalizes whitespace to single spaces.
    - Replaces backticks to avoid breaking markdown inline code formatting.
    - Optionally truncates to ``max_len`` characters (``None`` disables truncation).
      For very small ``max_len`` values (<=3), truncation uses dot-only output that
      still respects the requested maximum width.
    """
    try:
        raw_text = str(value)
    except Exception as exc:  # defensive: hostile/custom __str__
        try:
            exc_text = str(exc)
        except Exception:
            exc_text = type(exc).__name__
        raw_text = f"<{type(value).__name__} str-error: {exc_text}>"

    text = raw_text.replace("`", "'")
    text = " ".join(text.split())

    if max_len is not None:
        effective_max_len = max(0, max_len)
        if len(text) > effective_max_len:
            if effective_max_len <= 3:
                return "." * effective_max_len
            return f"{text[: effective_max_len - 3]}..."

    return text
