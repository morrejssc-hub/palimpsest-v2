# Changelog

## 2026-03-10

- Added a lightweight hook-driven state machine runtime in `palimpsest_runtime.state_machine`.
- Exported `StateMachine`, `Transition`, and `InvalidTransitionError` from the package root.
- Added runtime tests covering transition ordering, invalid transitions, and failure hooks.
