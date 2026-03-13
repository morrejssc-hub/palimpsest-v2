# Changelog

## 2026-03-10

- Updated the Arbiter to use the current lightweight generation state machine: `IDLE -> SMOKE_TESTING -> EVALUATING -> IDLE`.
- Added lightweight smoke-stage handling for `tag_ci_result`, with Supervisor auto-passing smoke before routing the evaluation turn.
- Added tests for the new arbiter transitions and succession-trigger preparation.
