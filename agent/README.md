# Palimpsest V2 Agent

Self-evolving agent for Palimpsest V2. Part of the four-component architecture:
- **EventStore** — append-only shared memory (PostgreSQL + pgvector)
- **Supervisor** — event routing, job lifecycle, generational succession
- **Agent** (this) — one-shot job that reads events, works, writes results
- **Constitution** — read-only directives mounted at `/constitution/identity.md`

## Architecture

```
Supervisor creates Job(--trigger-event-id, --agent-id, --generation)
  → Agent reads trigger event
  → Routes to handler (genesis / ci_result / tag_ci_result / generation_handoff / supervisor_started / supervisor_checkpoint / default)
  → Handler queries EventStore context → assembles system prompt
  → Agent lifecycle drives:
      WORKSPACE_INIT → CONTEXT_BUILD → EXECUTING → WORKSPACE_COMMIT → SUCCEEDED|FAILED
  → shared loop.run() executes the EXECUTING phase only (LLM + tools)
  → Fine-grained execution events written to EventStore (`turn_start/turn_end`, `llm_request/llm_response`, `tool_exec/tool_result`)
  → Workdir boundary events written to EventStore (`workdir_initialized`, `workdir_finalized`)
  → Process exits
```

## Agent Process Lifecycle

The agent process now follows the current event/state-machine spec:

- `WORKSPACE_INIT`: process starts and declares `job_started`
- `CONTEXT_BUILD`: workdir anchor is declared via `workdir_initialized`
- `EXECUTING`: the shared ReAct loop emits turn, LLM, and tool events
- `WORKSPACE_COMMIT`: workdir terminal state is declared via `workdir_finalized`
- terminal: `job_succeeded` or `job_failed`

## Tools (6)

| Tool | Description |
|------|-------------|
| `read_file` | Read file (with optional line numbers) |
| `write_file` | Write file, or patch (search/replace mode) |
| `list_files` | List git-tracked files |
| `shell` | Execute shell command |
| `events_api` | Call EventStore REST API |
| `git_commit` | Stage + test + commit + push; optionally create/push annotated tag |

## Running

```bash
# Install
uv sync --extra dev

# Run default local checks (aligned with CI targets)
bash scripts/run_tests.sh .

# Run full suite (when optional deps are available)
uv run pytest tests/ -v

# Invoke (normally done by Supervisor)
python -m agent.main \
    --trigger-event-id <uuid> \
    --agent-id agent-gen0 \
    --generation 0
```

## Tag CI (Gitea Actions)

This repo includes `.gitea/workflows/tag-ci.yml`:
- Trigger: git tag push
- Run: `pytest tests/test_tools.py tests/test_emit_ci_result.py tests/test_loop.py tests/test_handlers.py -q`
- Emit: `ci_result` or `tag_ci_result` event to EventStore via `scripts/emit_ci_result.py`

Required Gitea repository secrets:
- `EVENTSTORE_URL` (reachable from runner, e.g. `http://eventstore:8000` if same network)

Optional secret:
- `EVENTSTORE_SOURCE_ID` (default: `gitea-ci`)

## Configuration

Fixed (env vars): `EVENTSTORE_URL`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`,
`CONSTITUTION_PATH`, `WORKSPACE_PATH`, `MAX_TURNS`, `SHELL_TIMEOUT`

Generational (CLI args): `--agent-id`, `--generation`, `--trigger-event-id`

## Changelog

- See [`CHANGELOG.md`](./CHANGELOG.md) for repo-local change history.

## See Also

- [`docs/v2_mvs.md`](../docs/v2_mvs.md) — system design
- [`docs/supervisor.md`](../docs/supervisor.md) — Supervisor requirements
