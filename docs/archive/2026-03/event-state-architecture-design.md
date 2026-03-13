# Event And State Architecture Design

## Context

Palimpsest is still in a high-change phase. Event names, payloads, and state
transition rules will continue to evolve as agent behavior evolves. The current
shared hook-driven state machine in `runtime` is too generic to serve as the
long-term foundation for this work:

- it is process-local and not replay-oriented
- it does not express domain event contracts
- it mixes transition control with hook-side effects
- it creates an extra abstraction layer that must be updated whenever the domain changes

This design replaces that approach with an explicit event protocol plus
domain-level reducers.

## Goals

- Unify how `agent`, `supervisor`, and CI-related flows are modeled.
- Make event contracts explicit and easy to evolve.
- Ensure every state transition is traceable to consumed events.
- Ensure every meaningful state transition emits explicit events.
- Remove the shared generic runtime state machine abstraction.
- Keep the architecture simple enough to change frequently without high refactor cost.

## Non-Goals

- Introduce a heavyweight workflow engine or FSM framework.
- Encode every internal variable mutation as an event.
- Solve all product-level workflow design in this document.

## Core Decisions

### 1. Event protocol is keyed by `type`

`source` and `type` remain separate fields.

Reason:

- EventStore already models `source` as a registered structure with stable identity and metadata.
- Keeping `source` separate avoids collapsing transport identity and domain type into one string.
- The protocol should align with the existing system shape where contract lookup
  and payload validation are keyed by `type`.

Implication:

- `source` remains part of the event instance and EventStore identity model.
- Contract lookup and validation should use `type`.

### 2. Each event type belongs to exactly one source namespace

A given `type` string must not appear under multiple `source` namespaces.

Reason:

- Seeing a `type` alone should be sufficient to identify the producing source
  without consulting the registry.
- If two sources need to express a similar semantic, they should define
  distinct type names that make the origin unambiguous.

Implication:

- `type` is globally unique across all sources.
- Protocol registration should reject duplicate type names across sources.

### 3. No "allowed sources" list is needed

Because each `type` belongs to exactly one source namespace, producer identity
is already part of the protocol design. There is no need for a separate
"allowed source" constraint layer.

### 4. Shared generic runtime state machine will be removed

`runtime` returns to being an execution/runtime utility layer only.

It should not define or host system-level state semantics for:

- succession
- evaluation
- agent lifecycle
- any other domain workflow

### 5. All workflow handling uses the same shape

Each workflow domain is modeled as:

- a declarative domain protocol (states, transitions, produced/consumed events)
- explicit domain state
- a pure reducer
- a command executor

This applies consistently across `agent`, `supervisor`, and future workflow
owners.

## Architecture

### Protocol layer

The protocol layer lives in `contracts`.

Its responsibilities:

- define event names for each source namespace
- define payload schemas
- define event specs keyed by `type`
- expose lookup/validation helpers

Protocol model:

```python
@dataclass(frozen=True)
class EventSpec:
    type: str
    payload_model: type[BaseModel]
    source: str
    consumers: tuple[str, ...]
```

Notes:

- `type` is the protocol lookup key.
- `source` is descriptive metadata about the owning namespace.
- `consumers` is descriptive protocol metadata, not an authorization system.
- Validation should normalize payloads through the declared schema.

### Declarative domain protocol

Each workflow domain declares its protocol as code. A domain protocol contains
three things:

1. **State space and legal transitions**: which states exist and which
   transitions between them are permitted.
2. **Produced events**: events this domain emits and under which transitions.
3. **Consumed events**: events from other domains that this domain subscribes
   to and which transitions they may trigger.

These three are unified in a single declarative structure per domain. This is
not external configuration; it lives in domain code as the authoritative
reference for the domain's behavior contract.

Supervisor's protocol should be comprehensive, covering succession, evaluation,
job lifecycle, and intervention flows. Agent's protocol only needs to cover its
own execution lifecycle.

Example shape:

```python
# supervisor domain protocol (illustrative)

class EvaluationState(StrEnum):
    IDLE = "idle"
    EVALUATING = "evaluating"

TRANSITIONS = {
    EvaluationState.IDLE: {EvaluationState.EVALUATING},
    EvaluationState.EVALUATING: {EvaluationState.IDLE},
}

PRODUCED_EVENTS = {
    (EvaluationState.IDLE, EvaluationState.EVALUATING): (
        EVALUATION_STARTED,
    ),
    (EvaluationState.EVALUATING, EvaluationState.IDLE): (
        EVALUATION_END,
        # or GENERATION_REJECTED depending on path
    ),
}

CONSUMED_EVENTS = {
    TAG_CI_RESULT: {
        "from": EvaluationState.IDLE,
        "to": EvaluationState.EVALUATING,
    },
    GENERATION_EVALUATION: {
        "from": EvaluationState.EVALUATING,
        "to": EvaluationState.IDLE,
    },
}
```

This makes the domain's state machine, event production, and event consumption
inspectable without reading reducer implementation.

### Consumer / producer model

Consumers and producers should be explicit in the architecture.

Producer responsibilities:

- emit only events defined in its own source namespace
- provide payloads that validate against the matching spec

Consumer responsibilities:

- subscribe to specific event `type`s
- pass matching events into the correct reducer
- execute all commands from the resulting Decision

This makes ownership visible and avoids implicit cross-domain coupling.

### Domain state

Each domain defines its state as a frozen dataclass.

```python
@dataclass(frozen=True)
class SupervisorDomainState:
    active_generation: int
    evaluation: EvaluationState
    candidate: CandidateInfo | None
    consecutive_failures: int
    paused: bool
    # ...
```

State invariant: **every field in the domain state must be reproducible by
replaying the event stream through the reducer.** If a field cannot be derived
from event replay, it does not belong in domain state; it belongs in a
runtime view managed outside the reducer.

### Reducer model

Each workflow domain owns a reducer.

Shape:

```python
Decision = reduce(state, event)
```

Where `Decision` contains:

- `next_state`: the new domain state after processing the event
- `events`: domain facts to be written to EventStore
- `side_effects`: non-event commands to be executed (e.g., update runtime view)

```python
@dataclass(frozen=True)
class Decision:
    next_state: State
    events: tuple[EventDraft, ...]
    side_effects: tuple[Command, ...]
```

There is no separate disposition enum. The outcome of processing an event is
fully expressed by the Decision itself:

- State changed and events emitted: the event was applied.
- No state change, no events: the event was observed but did not alter the
  domain.
- A rejection event emitted (e.g., `generation_rejected`): the event was
  rejected, and the rejection is itself a domain fact.
- Identical decision to a previous run: duplicate/idempotent handling.

The events themselves carry the semantic meaning of what happened. Adding a
separate classification label would duplicate information that is already
expressed in the event stream.

Reducer requirements:

- pure function
- no direct EventStore writes
- no direct network side effects
- deterministic output for a given `(state, event)`

### Replay and state reconstruction

Reducers must support replay. State reconstruction from an event stream is the
fold of the reducer over the event sequence:

```python
def rebuild_state(
    events: Iterable[Event],
    initial: State = INITIAL_STATE,
) -> State:
    state = initial
    for event in events:
        decision = reduce(state, event)
        state = decision.next_state
    return state
```

This is an architectural constraint, not just an implementation convenience:

- `reduce(state, event)` must produce the same `next_state` regardless of
  whether the event is being processed live or during replay.
- The reducer must not branch on "is this a replay?" or "is this live?".
- `rebuild_state` is the canonical way supervisor restores its domain state
  after restart.

### Command execution

Commands produced by reducers are executed outside the reducer.

The Decision separates two kinds of output:

- `events`: domain facts to be appended to EventStore. These are the durable
  record of what happened.
- `side_effects`: transient operations such as updating an in-memory runtime
  view, triggering a job dispatch, or similar non-event actions.

Both are executed by the command executor, but they have different semantics:
events are persisted facts, side effects are ephemeral operations.

Idempotency rule: a Decision's commands must be safe to retry as a unit. If the
command executor fails partway through, it should re-execute the entire
Decision's commands rather than attempting partial retry. This design does not
assume EventStore performs semantic deduplication.

### Idempotency and duplicate handling

EventStore should remain append-only. It should not attempt payload-level
semantic deduplication.

Duplicate handling is a domain concern and must be implemented in reducers
through replayable state plus stable domain correlation keys.

Existing keys already provide the right foundation for this:

- `generation`
- `job_id`
- `turn_id`
- `task_id`
- `evaluation_id`
- `trigger_event_id`

Rules:

- Critical events must carry stable domain keys suitable for idempotent
  handling.
- Reducers decide whether an event represents a new fact or a repeated
  observation of an already-applied fact.
- Replayed, retried, or duplicated events may be observed again, but must not
  advance domain state twice.
- Duplicate absorption should be based on domain meaning and stable keys, not
  payload-wide equality checks.

### Reducer testability contract

Every reducer test must follow a uniform shape:

1. Construct an initial State.
2. Input one Event.
3. Assert the Decision's `next_state`, `events`, and `side_effects`.
4. No mocking of EventStore, network, or filesystem is required.

If a reducer test requires mocking external dependencies, the reducer is impure
and this is a design defect that must be corrected.

## State/Event Invariants

The system should enforce these rules:

1. Every state transition must be caused by an input event.
2. Every meaningful state transition must emit at least one output event.
3. No event should be silently dropped. Every consumed event must produce a
   Decision, even if that Decision contains no state change and no events.
4. No meaningful domain state mutation should exist only in memory. If it
   matters, it must be in the event stream.
5. Domain state must be fully reconstructable from the event stream via replay.

## Event Granularity

"Every meaningful state transition emits an event" does not mean every tiny
field mutation needs a separate event.

Event boundaries should follow domain meaning:

- evaluation started
- evaluation rejected
- handoff accepted
- intervention started

Not low-level transient implementation details.

This keeps the event model understandable and prevents event explosion.

## Domain Boundaries

### `contracts`

Owns:

- event protocol definitions (EventSpec registry)
- payload schemas
- spec registry keyed by `type` with global type uniqueness
- protocol validation helpers

Does not own:

- workflow runtime state
- dispatch decisions
- side effects
- domain protocol declarations (those belong to each domain)

### `supervisor`

Owns:

- declarative domain protocol for succession, evaluation, job lifecycle,
  and intervention
- frozen domain state for its workflow
- reducer for all consumed events
- command executor for reducer output
- runtime view updates derived from side effects

### `agent`

Owns:

- declarative domain protocol for its own execution lifecycle
- frozen domain state for its own workflow
- reducer for its own consumed events
- explicit emission of agent events through reducer decisions

Agent's domain protocol is scoped to its own lifecycle. It does not need to
model supervisor or cross-domain flows.

### `runtime`

Owns:

- workspace preparation
- execution environment helpers
- command launching

It should not own workflow or domain state semantics.

## Migration Phases

### Phase 1: establish protocol model in `contracts`

- Introduce `EventSpec` keyed by `type` with global type uniqueness
  enforcement and source namespace metadata.
- Organize specs as per-source modules with a merged registry.
- Keep payload validation lookup on `type`.
- Enforce registered specs for critical domain events first; allow unregistered
  events temporarily for non-critical paths.

### Phase 2: introduce reducer-based workflows

Supervisor:

- Define declarative domain protocol (states, transitions, produced/consumed
  events).
- Define frozen domain state.
- Implement reducer as pure function.
- Implement command executor to apply Decisions.
- Replace scattered arbiter/main-loop transition logic.

Agent:

- Define declarative domain protocol for execution lifecycle.
- Define frozen domain state.
- Implement reducer as pure function.
- This establishes the correct foundation for agent self-evolution: the agent
  can safely modify a pure reducer with predictable consequences.

### Phase 3: align agent workflow to the same model

- Migrate agent workflow after the protocol layer and supervisor reducer are
  stable.
- Reuse the same reducer and Decision structure already proven in supervisor.

### Phase 4: remove runtime state machine

- Delete `palimpsest_runtime.state_machine`.
- Remove tests and imports tied to that abstraction.
- Confirm runtime remains a thin execution layer only.

## Why This Is The Recommended Design

Compared with retaining the current generic FSM helper:

- it is easier to change when events and states evolve frequently
- it centralizes domain semantics in reducers rather than hooks
- it keeps protocol ownership in `contracts`
- it makes replay and recovery straightforward
- it makes tests uniform: event stream in, decision out
- it gives the agent a safe, predictable structure to evolve

Compared with a heavyweight workflow engine:

- it preserves flexibility during a high-change phase
- it avoids locking the project into framework-specific modeling
- it keeps implementation cost proportional to current needs

## Resolved Design Questions

- **Protocol spec organization**: per-source modules with a merged registry.
- **Spec enforcement**: critical domain events first, progressive enforcement.
- **Duplicate handling**: reducer-level idempotency using stable domain keys,
  not EventStore semantic deduplication.
- **Migration order**: `contracts`, then `supervisor`, then `agent`, then
  runtime FSM removal.
- **Disposition**: no separate disposition enum; outcomes are expressed by the
  events in the Decision and the explicit semantics of side effect code.
- **Type uniqueness**: each type belongs to exactly one source; no cross-source
  type sharing.

## Recommendation

Proceed with a uniform reducer-based architecture:

- explicit protocol in `contracts` with `type` keying and global type
  uniqueness
- declarative domain protocols in each workflow owner
- frozen domain state reconstructable from event replay
- pure reducers for workflow logic
- Decision = events + side effects, no disposition enum
- side effects only through command execution with idempotent retry
- reducer-level duplicate absorption using stable domain keys
- delete the shared runtime state machine last
- uniform test contract: state in, event in, decision out, no mocks

This is the cleanest option for maintainability under frequent event and state
model evolution, and provides the correct foundation for agent self-evolution.
