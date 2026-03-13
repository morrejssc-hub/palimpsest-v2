from __future__ import annotations

from agent.handlers.rendering import inline_text


def test_inline_text_normalizes_markdown_sensitive_and_whitespace_content():
    value = "  value-with-`ticks`\nnext\tline  "

    rendered = inline_text(value)

    assert rendered == "value-with-'ticks' next line"


def test_inline_text_supports_disabling_truncation():
    value = "x" * 130

    rendered = inline_text(value, max_len=None)

    assert rendered == value


def test_inline_text_handles_small_truncation_limits_safely():
    value = "abcdef"

    assert inline_text(value, max_len=3) == "..."
    assert inline_text(value, max_len=2) == ".."
    assert inline_text(value, max_len=1) == "."
    assert inline_text(value, max_len=0) == ""


def test_inline_text_treats_negative_truncation_limit_as_zero_width():
    value = "abcdef"

    rendered = inline_text(value, max_len=-5)

    assert rendered == ""


def test_inline_text_survives_unstringifiable_values_and_exceptions():
    class BadExc(Exception):
        def __str__(self):
            raise RuntimeError("cannot stringify exception")

    class BadStr:
        def __str__(self):
            raise BadExc()

    rendered = inline_text(BadStr())

    assert rendered == "<BadStr str-error: BadExc>"
