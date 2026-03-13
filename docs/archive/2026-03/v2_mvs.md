# Palimpsest V2 — MVS Architecture Notes

## Current direction

Palimpsest MVS is now centered on three durable truths:

1. **EventStore** is the authoritative execution history.
2. **Git repositories + persistent workspace** are the authoritative code state.
3. **Flux-managed `k3s-config`** is the authoritative deployment state.

The system is no longer modeled as a one-shot bootstrap demo. It is modeled as an evolving single-job system with inherited state across runs.

---

## Current deployed shape

### Shared packages
- `contracts`: shared schemas, event names, EventStore client
- `runtime`: shared execution layer for clone / checkout / launch

### Main services
- `eventstore`: append-only execution history
- `supervisor`: observer-controller for job lifecycle and generation handoff
- `agent`: one-shot coding job launched by Supervisor

### Deployment model
- Flux watches `k3s-config`
- `supervisor` and `eventstore` run from stable runtime base image
- business code is fetched from git at runtime
- agent jobs now reuse a **persistent workspace PVC** instead of `emptyDir`

---

## Prompt model

Prompt responsibilities are now intentionally split.

### 1. Constitution
**Path:** `k3s-config/apps/base/palimpsest/constitution-configmap.yaml`

The constitution defines:
- what Palimpsest is for
- what good evolution means
- stable invariants
- safety constraints
- generational direction

It should stay relatively stable and is injected by deployment.

### 2. System prompt
**Path:** `agent/system.md`

The system prompt defines:
- how the agent should work inside one job
- workflow expectations
- use of tools, git, tests, and persistent workspace
- continuity expectations

This is tracked in the `agent` repository and may evolve with the agent.

### 3. Identity
**Path:** `agent/identity.md`

Identity defines:
- who the agent is
- what role it plays
- what actions it is allowed to take
- how it should treat inherited work

---

## Current event model

### Agent lifecycle
- `job_started`
- `job_succeeded`
- `job_failed`

These are authored by the agent itself.

### Supervisor observation / control events
- `supervisor_started`
- `supervisor_state_rebuilt`
- `supervisor_checkpoint`
- `supervisor_recovery_failed`
- `supervisor_paused`
- `turn_dispatched`
- `job_observed_succeeded`
- `job_observed_failed`

These are authored by Supervisor as observer-controller events.

### Generation events
- `commit_ci_result`
- `tag_ci_result`
- `evaluation_started`
- `generation_evaluation`
- `generation_handoff`
- `generation_rejected`
- `evaluation_end`

---

## Supervisor role

Supervisor is **not** the strategic mind of the system.

Supervisor may:
- rebuild runtime state from EventStore
- dispatch jobs according to explicit routing rules
- observe running / failed / missing jobs
- emit checkpoints
- pause after repeated failures
- perform bounded startup recovery
- perform bounded continuation dispatch from checkpoints

Supervisor must not:
- decide the long-term goal of the system
- choose strategy on behalf of the agent
- invent business intent

---

## Continuity model

### Execution continuity
Supervisor emits periodic checkpoints.

A checkpoint may trigger a continuation job only under explicit mechanical conditions:
- no active job exists
- system is not paused
- last job ended successfully
- idle time has exceeded the configured continuation threshold

This is intentionally observer-driven, not strategy-driven.

### Code continuity
Code continuity is currently implemented through a **shared persistent workspace PVC** for agent jobs.

Implications:
- uncommitted work can survive across jobs
- later jobs are expected to inspect inherited git state before editing
- prompt instructions explicitly tell the agent not to treat workspace state as disposable scratch

This is the current MVS answer to unfinished but useful work.

---

## Runtime behavior notes

### Runtime image
The base image remains stable and generic.

### Git dependency behavior
`contracts` is pulled from git at runtime and should not be treated as image-baked state.

### Lockfiles
`uv.lock` is no longer tracked in the main runtime-evolving repos because it created stale shared-contract pinning across repositories.

---

## Current known-good conclusions

1. Flux activation is the primary path; ad hoc manual manifests are no longer the main operational route.
2. Shared `contracts` + `runtime` is the correct decomposition.
3. EventStore must remain the main historical truth source.
4. Supervisor must keep to observation and bounded control.
5. Prompt responsibilities must remain split between constitution, system prompt, and identity.
6. Persistent workspace is the simplest current answer for inherited unfinished code under a strict single-job model.
7. tag-based generational chain has been verified in production-like k3s runtime:
   `tag_ci_result -> evaluation_started -> generation_evaluation -> generation_handoff -> evaluation_end`.

---

## Developer conventions (short form)

### Truth sources
- Execution truth: EventStore
- Code truth: git history + persistent workspace
- Deployment truth: `k3s-config` via Flux

### Prompt split
- Constitution: what good evolution is, stable goals, invariants
- System prompt: how the agent should operate inside one job
- Identity: who the agent is and how it should relate to inherited work

### Supervisor boundary
- May observe, checkpoint, dispatch by explicit rules, pause, and repair missing lifecycle facts
- Must not choose strategic goals or invent business direction

### Continuation rules
- Continuation is checkpoint-triggered, not strategy-triggered
- It may run only when there is no active job, the system is not paused, the last job succeeded, and idle time exceeded the continuation threshold
- Continuation should inherit the persistent workspace and continue useful unfinished work

### Workspace rules
- Agent jobs must assume the workspace is inherited, not fresh
- Uncommitted work may be valid inherited state
- Useful work should be preserved through tests, commits, pushes, or at minimum a legible inheritable workspace

### Event rules
- Agent writes its own lifecycle facts
- Supervisor writes observer/control facts
- Source boundaries should remain explicit

## Next architectural work

1. Add coexistence-window orchestration for Gen N + Gen N+1.
2. Add explicit smoke/regression stage before final handoff.
3. Tighten handoff admission (reduce fallback reliance).
4. Reduce queue noise from frequent commit CI bursts.
5. Add better prompt/version observability into EventStore if needed.
