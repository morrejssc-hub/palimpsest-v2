# palimpsest-eventstore

Append-only event store service for the Palimpsest V2 agent system.

Code layout follows `src/` convention: main package at `src/eventstore`.

## Development

```bash
uv sync --extra test
uv run pytest
```

## API notes

- `GET /events` supports cursor pagination with query param `cursor`.
- When another page exists, response header `X-Next-Cursor` is returned.
