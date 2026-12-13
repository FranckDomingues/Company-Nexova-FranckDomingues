-- 0003 — telemetry_events: append-only storage for TelemetryEvents (PostgreSQL / Supabase).
--
-- Apply in one transaction (idempotent):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -1 -f infra/migrations/0003_telemetry_events.sql
-- The API declares this table outside SQLModel.metadata, so startup create_all never creates it: this
-- script is the only owner of its indexes, immutability trigger and row-level security.
--
-- Mapping from the TelemetryEvent envelope (docs/telemetry/telemetry-plan.md §13):
--   timestamp ← event.timestamp · service ← source (backoffice_web → backoffice) · event_type ← event_type
--   level ← derived from event_type · value ← headline number of the event · message ← readable summary
--   tags ← properties (allowlist only) + "_envelope" {eventId, sessionId, userId, schemaVersion, requestId,
--          source, environment, appVersion}

CREATE TABLE IF NOT EXISTS public.telemetry_events (
    id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    "timestamp" timestamptz NOT NULL,
    service     text        NOT NULL,
    event_type  text        NOT NULL,
    level       text        NOT NULL DEFAULT 'info',
    value       numeric     NULL,
    message     text        NULL,
    tags        jsonb       NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT ck_telemetry_events_service    CHECK (service IN ('backoffice', 'api', 'job')),
    CONSTRAINT ck_telemetry_events_event_type CHECK (event_type ~ '^[a-z]+(_[a-z]+)+$'),
    CONSTRAINT ck_telemetry_events_level      CHECK (level IN ('info', 'warn', 'error')),
    CONSTRAINT ck_telemetry_events_tags       CHECK (jsonb_typeof(tags) = 'object')
);

COMMENT ON TABLE public.telemetry_events IS
    'Append-only telemetry (POST /telemetry/events). Rows are immutable: UPDATE/DELETE/TRUNCATE are rejected.';

-- The three indexes that keep it queryable at scale: time ranges, event type filters, JSONB lookups in tags.
CREATE INDEX IF NOT EXISTS ix_telemetry_events_timestamp  ON public.telemetry_events ("timestamp");
CREATE INDEX IF NOT EXISTS ix_telemetry_events_event_type ON public.telemetry_events (event_type);
CREATE INDEX IF NOT EXISTS ix_telemetry_events_tags       ON public.telemetry_events USING gin (tags);

-- Immutability: telemetry events are facts. No UPDATE, DELETE or TRUNCATE, whoever runs it.
-- (A future retention policy must be its own reviewed migration that drops these triggers deliberately.)
CREATE OR REPLACE FUNCTION public.telemetry_events_reject_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'telemetry_events is append-only: % is not allowed', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END;
$$;

DROP TRIGGER IF EXISTS trg_telemetry_events_no_update_delete ON public.telemetry_events;
CREATE TRIGGER trg_telemetry_events_no_update_delete
    BEFORE UPDATE OR DELETE ON public.telemetry_events
    FOR EACH ROW EXECUTE FUNCTION public.telemetry_events_reject_change();

DROP TRIGGER IF EXISTS trg_telemetry_events_no_truncate ON public.telemetry_events;
CREATE TRIGGER trg_telemetry_events_no_truncate
    BEFORE TRUNCATE ON public.telemetry_events
    FOR EACH STATEMENT EXECUTE FUNCTION public.telemetry_events_reject_change();

-- Supabase exposes the public schema through its REST API: enable RLS with no policies so the anon and
-- authenticated roles cannot read or write telemetry. The API connects as the table owner (bypasses RLS).
ALTER TABLE public.telemetry_events ENABLE ROW LEVEL SECURITY;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON public.telemetry_events FROM anon;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON public.telemetry_events FROM authenticated;
    END IF;
END;
$$;
