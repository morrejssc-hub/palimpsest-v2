# Changelog

## 2026-03-10

- Added `AgentLifecycle` to model the documented four-stage agent process.
- Moved process lifecycle emission out of `loop.py`; the loop now emits execution-phase turn/LLM/tool events only.
- Switched agent lifecycle reporting to `job_started -> workdir_initialized -> ... -> workdir_finalized -> job_succeeded|job_failed`.
- Added tests for the new lifecycle adapter and updated loop expectations.
