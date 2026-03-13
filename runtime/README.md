# runtime

Package name: `palimpsest-runtime`

Thin execution runtime for Palimpsest.

## Container image

This repository also provides a minimal base image for Palimpsest runtime workloads.
The image includes:
- Python 3.12
- uv
- git
- openssh-client
- bash
- curl
- ca-certificates
- palimpsest-runtime

It does not include business repositories or `palimpsest-contracts`.
Those remain runtime-resolved from git.

Scope:
- prepare workspace
- clone/fetch git repo
- checkout ref or sha
- launch target command
- provide a minimal shared state-machine primitive for other Palimpsest services
- propagate stdout/stderr and exit code

Non-goals:
- CI
- validation or judgment
- Gitea API
- business logic orchestration

## Shared State Machine

`palimpsest-runtime` now also exposes a small hook-driven state machine helper:

- explicit transition graph validation
- `before_transition` / `after_transition`
- `on_enter` / `on_exit`
- `on_invalid_transition`
- `on_terminal`
- `on_failure`

It is intentionally generic: it does not know about EventStore, event names, or
domain-specific IDs. Higher-level services bind those concerns in their own
hooks.
