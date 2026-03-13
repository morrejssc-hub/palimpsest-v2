# Palimpsest k3s MVS Runbook

## Current status

The system runs on Flux + k3s with these verified properties:

- `eventstore` is serving and storing append-only events.
- `supervisor` is dispatching and reconciling jobs.
- generation chain has been observed end-to-end at least once.
- manual intervention API is available (`/control/intervene`).
- Agent jobs run on shared runtime image and fetch business repo at runtime.

## Current operational truths

### Deployment truth
- source repo: `k3s-config`
- Flux applies `clusters/k3s`

### Runtime truth
- runtime base image: `palimpsest-runtime-base:mvs1`
- repo state is anchored by git ref/commit at runtime

### Prompt truth
- constitution: ConfigMap from `k3s-config`
- system prompt: `agent/system.md`
- identity prompt: `agent/identity.md`

## Important paths

### Deployment manifests
- `k3s-config/apps/base/palimpsest/`

### Prompt files
- `k3s-config/apps/base/palimpsest/constitution-configmap.yaml`
- `agent/system.md`
- `agent/identity.md`

### Core runtime code
- `supervisor/src/supervisor/main.py`
- `supervisor/src/supervisor/executor.py`
- `runtime/src/palimpsest_runtime/git_ops.py`
- `agent/src/agent/context.py`

## Checkpoint / continuation settings

From `k3s-config/apps/base/palimpsest/supervisor.yaml`:

- `SUPERVISOR_CHECKPOINT_INTERVAL=60.0`
- `SUPERVISOR_CONTINUATION_IDLE_SECONDS=120.0`
- `SUPERVISOR_FAILURE_PAUSE_THRESHOLD=3`

Behavior notes:

- Supervisor emits checkpoint roughly every 60s.
- Continuation dispatch requires: no active jobs, not paused, last status succeeded, and idle threshold reached.
- Idle timer is now anchored by latest CI-result event timestamp (fallback to last job exit timestamp).

## Common commands

### Force Flux reconcile
```bash
kubectl -n flux-system annotate gitrepository flux-system reconcile.fluxcd.io/requestedAt="$(date -u +%FT%TZ)" --overwrite
kubectl -n flux-system annotate kustomization flux-system reconcile.fluxcd.io/requestedAt="$(date -u +%FT%TZ)" --overwrite
```

### Restart key deployments
```bash
kubectl -n palimpsest rollout restart deploy/palimpsest-supervisor
kubectl -n palimpsest rollout restart deploy/eventstore
```

### Inspect current state
```bash
kubectl -n palimpsest get pods,jobs,pvc
kubectl -n palimpsest logs deploy/palimpsest-supervisor --tail=200
kubectl -n palimpsest logs deploy/eventstore --tail=200
```

## Operator checklist (short form)

### Healthy state
- `eventstore` and `supervisor` are Ready.
- checkpoints keep appearing.
- queue eventually drains (`/status.queue_length` returns 0 after bursts).

### If jobs fail repeatedly
1. read latest `job_observed_failed.detail`
2. check whether `supervisor_paused` was emitted
3. inspect pod/job logs and runner network health
4. fix root cause before manual retries

### If succession stalls
1. verify last `tag_ci_result` payload
2. verify `evaluation_started` exists
3. verify `generation_evaluation` and `generation_handoff` sequence
4. verify `evaluation_end` and `active_generation` advance

## Active caveats

- CI stability still depends on runner network and package index reachability.
- commit-triggered CI can introduce queue noise during heavy churn.
- coexistence window + next-generation smoke orchestration is not implemented yet.
