#!/usr/bin/env bash
# run_tests.sh — pytest runner for the agent to call via shell()
# Usage: run_tests.sh [workspace] [pytest args...]
# If no pytest args are provided, runs the same focused default targets as CI.
# Returns exit 0 on pass, non-zero on failure.
set -euo pipefail

WORKSPACE="$(pwd)"
if [ "$#" -gt 0 ] && [ -d "$1" ]; then
    WORKSPACE="$1"
    shift
fi

cd "$WORKSPACE"

echo "=== Running tests in $WORKSPACE ==="

TEST_ARGS=("$@")
if [ "${#TEST_ARGS[@]}" -eq 0 ]; then
    # Keep local default checks aligned with CI coverage.
    TEST_ARGS=(tests/test_tools.py tests/test_emit_ci_result.py tests/test_loop.py tests/test_handlers.py tests/test_main.py tests/test_rendering.py)
fi

if command -v uv >/dev/null 2>&1; then
    # Pull test deps on-demand when the environment is minimal.
    # Keep this list aligned with CI bootstrap checks (httpx/pydantic are imported by test targets).
    uv run --with pytest --with pytest-asyncio --with httpx --with pydantic python -m pytest -x -q --tb=short "${TEST_ARGS[@]}"
else
    python -m pytest -x -q --tb=short "${TEST_ARGS[@]}"
fi
