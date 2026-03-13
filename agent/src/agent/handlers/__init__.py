"""Handler package.

Importing handler modules has registration side effects via @register decorators.
Use :func:`load_builtin_handlers` to ensure all built-in handlers are registered.
"""
from __future__ import annotations


def load_builtin_handlers() -> None:
    """Import all built-in handler modules to populate the router registry."""
    # Imports are intentionally local for explicit side-effect loading.
    from . import (  # noqa: F401
        ci_result,
        default,
        genesis,
        handoff,
        supervisor_checkpoint,
        supervisor_started,
    )
