# Palimpsest Supervisor

The Supervisor is the core orchestrator for the Palimpsest V2 Minimum Viable System (MVS). It manages the lifecycle of agent generations, routing events, and handling the transition between different agent iterations.

## Features

- **Event-Driven Orchestration**: Subscribes to the EventStore and routes events to the appropriate agent generation.
- **Generation Management**: Ensures only one active job runs per generation at a time to maintain state consistency.
- **Arbiter State Machine**: Handles succession from tag candidate to finalized handoff with the current lightweight flow `IDLE -> SMOKE_TESTING -> EVALUATING -> IDLE`.
- **Webhooks & Polling**: Uses webhooks for real-time event notifications from EventStore, backed up by a periodic poller for reliability.
- **Pluggable Executors**: Supports `SubprocessExecutor` for local development and `K8sJobExecutor` (planned) for production Kubernetes environments.

## Development Setup

The Supervisor is built with Python 3.12+ and uses `uv` for dependency management.

```bash
# Install dependencies
uv sync

# Run the Supervisor locally
uv run python -m supervisor.main
```

## Monitoring Scripts

`scripts/supervisorctl.py` is the primary monitoring CLI (designed so it can be
split out to a dedicated ops-cli repo later).

```bash
# Combined snapshot: k8s jobs/pods + event stats + key lifecycle events
python3 ./scripts/supervisorctl.py snapshot

# Filter events by type/source/generation/turn/job
python3 ./scripts/supervisorctl.py events --type tag_ci_result --source gitea-ci
python3 ./scripts/supervisorctl.py events --generation 1 --turn-id <turn_id>

# Window-level diagnosis: counts, active turns, pending trigger events
python3 ./scripts/supervisorctl.py stats --limit 600

# Trace generation pipeline from latest tag_ci_result chains
python3 ./scripts/supervisorctl.py pipeline --chains 5

# k8s jobs/pods plus event-derived active turns
python3 ./scripts/supervisorctl.py jobs
```

Watch wrappers:

```bash
./scripts/watch_supervisor.sh
./scripts/watch_events.sh --type tag_ci_result
./scripts/watch_jobs.sh
./scripts/watch_pipeline.sh --chains 3
```

Global options:

- `-n, --namespace <ns>`: Kubernetes namespace (default: `palimpsest`)
- `--eventstore-target <target>`: kubectl exec target for EventStore (default: `deploy/eventstore`)
- `--eventstore-url <url>`: EventStore API base URL inside target (default: `http://127.0.0.1:8000`)
- `--watch <seconds>`: periodic refresh loop for any subcommand

## Controlled Intervention API

Supervisor provides bounded operator controls through API endpoints. These queue
actions for the Supervisor loop and keep orchestration inside Supervisor logic.

```bash
# Pause dispatching
curl -s -X POST http://127.0.0.1:8080/control/pause \
  -H 'content-type: application/json' \
  -d '{"reason":"operator pause"}'

# Resume dispatching and reset failure counter
curl -s -X POST http://127.0.0.1:8080/control/resume \
  -H 'content-type: application/json' \
  -d '{"reason":"operator resume"}'

# Request one bounded manual dispatch
curl -s -X POST http://127.0.0.1:8080/control/dispatch \
  -H 'content-type: application/json' \
  -d '{"reason":"manual continuation"}'

# Emit an operator intervention event (special wakeup)
curl -s -X POST http://127.0.0.1:8080/control/intervene \
  -H 'content-type: application/json' \
  -d '{
    "instruction":"create and push tag eval-20260308-01 for CI probe",
    "purpose":"tag_ci_probe",
    "wait": true,
    "timeout_seconds": 1800
  }'
```

Notes:

- `dispatch` is blocked when the system is paused.
- `dispatch` is blocked when there are active jobs.
- `intervene` emits `operator_intervention` (source: `operator`).
- when that job is dispatched, Supervisor writes `operator_intervention_started`.
- when that job ends, Supervisor writes `operator_intervention_ended` (includes status/final output).
- `intervene` waits for the ending event by default and returns the result payload.
- `/status` now includes `control_queue_length`.

### Environment Variables

The Supervisor requires the following environment variables to run:

- `EVENTSTORE_URL`: URL of the Palimpsest EventStore (default: `http://127.0.0.1:8000`)
- `SUPERVISOR_API_PORT`: Port for the Supervisor's webhook/health API (default: `8080`)
- `SUPERVISOR_POLL_INTERVAL`: Fallback polling interval in seconds (default: `30.0`)
- `AGENT_COMMAND`: The command used to launch the agent in `SubprocessExecutor` mode (e.g., `uv run --directory ../agent python -m agent.main`)
- `GITEA_TOKEN` (optional): Token for the Gitea API to auto-merge reviewed anchors during succession finalization.

## Architecture

The Supervisor is composed of several key components:

- `main.py`: The entry point and main event loop.
- `api.py`: FastAPI server for receiving `/webhook` notifications and providing `/health`, `/status` endpoints.
- `poller.py`: Fetches missed events from the EventStore.
- `router.py`: Matches events against agent subscriptions and enqueues them for execution.
- `executor.py`: Launches agent jobs and monitors their status.
- `arbiter.py`: The generation state machine governing `IDLE -> SMOKE_TESTING -> EVALUATING -> IDLE`.

## Current Succession Flow

For `tag_ci_result(passed=true)` the Supervisor currently uses a lightweight but
explicit two-stage protocol:

1. Enter `SMOKE_TESTING` and emit `evaluation_started`
2. Auto-pass the smoke stage in Supervisor for now
3. Route the evaluation turn to the current generation
4. Consume `generation_evaluation`
5. Emit `generation_handoff` or `generation_rejected`
6. Emit `evaluation_end`

This keeps the documented state boundaries explicit while leaving deeper smoke
checks to a later implementation step.

## Changelog

- See [`CHANGELOG.md`](./CHANGELOG.md) for repo-local change history.
