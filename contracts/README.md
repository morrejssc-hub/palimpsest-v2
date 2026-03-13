# contracts

Package name: `palimpsest-contracts`

Shared protocol layer for Palimpsest.

Scope:
- event type constants
- event payload schemas
- lightweight EventStore HTTP client

Recent protocol additions:
- workdir lifecycle events: `workdir_initialized`, `workdir_finalized`
- phase-aware job lifecycle payloads
- generation succession payloads aligned with the current event/state-machine spec

Event payload schemas are centrally registered in:
- `src/palimpsest_contracts/models.py` (`EVENT_PAYLOAD_SCHEMAS`)
- Event specs with source metadata are tracked in `EVENT_SPECS` and keyed by `type`.

Adding a new typed event payload:
1. Define a `BaseModel` payload class.
2. Register it with `register_event_payload_schema("<event_type>", YourModel, source="<namespace>")`.
3. `EventCreate` will validate/normalize payloads automatically.

Current lifecycle-oriented payloads include:
- `JobLifecycleData`
- `WorkdirInitializedData`
- `WorkdirFinalizedData`
- `EvaluationStartedData`
- `EvaluationEndData`
- `GenerationEvaluationData`
- `GenerationHandoffData`
- `GenerationRejectedData`

Non-goals:
- service startup
- git operations
- CI logic
- Gitea API logic
