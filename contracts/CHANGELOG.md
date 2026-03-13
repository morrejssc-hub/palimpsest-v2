# Changelog

## 2026-03-10

- Added `workdir_initialized` and `workdir_finalized` event constants.
- Updated agent-internal event classification to use the new workdir lifecycle events.
- Added typed payload models for workdir lifecycle events and phase-aware job lifecycle events.
- Added contract tests for the new lifecycle payload validation.
