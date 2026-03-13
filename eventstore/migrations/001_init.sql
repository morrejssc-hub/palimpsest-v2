CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "pgcrypto";
CREATE EXTENSION IF NOT EXISTS "vector";

CREATE TABLE sources (
    id            TEXT PRIMARY KEY,
    kind          TEXT NOT NULL,
    metadata      JSONB NOT NULL DEFAULT '{}'::jsonb,
    registered_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE events (
    id         UUID PRIMARY KEY,
    source_id  TEXT NOT NULL REFERENCES sources(id),
    type       TEXT NOT NULL,
    ts         TIMESTAMPTZ NOT NULL DEFAULT now(),
    data       JSONB NOT NULL DEFAULT '{}'::jsonb,
    session_id UUID,
    embedding  vector(1536)
);

CREATE TABLE llm_responses (
    event_id           UUID PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE,
    model              TEXT NOT NULL,
    prompt_tokens      INTEGER NOT NULL,
    completion_tokens  INTEGER NOT NULL,
    total_tokens       INTEGER NOT NULL,
    latency_ms         INTEGER,
    cost               DOUBLE PRECISION
);

CREATE INDEX idx_events_ts ON events (ts);
CREATE INDEX idx_events_source ON events (source_id);
CREATE INDEX idx_events_type ON events (type);
CREATE INDEX idx_events_session ON events (session_id) WHERE session_id IS NOT NULL;
