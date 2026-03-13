-- Migration 002: Add webhooks table

CREATE TABLE webhooks (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    url         TEXT NOT NULL,
    event_types TEXT[] NOT NULL DEFAULT '{}',
    secret      TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_webhooks_event_types ON webhooks USING GIN (event_types);
