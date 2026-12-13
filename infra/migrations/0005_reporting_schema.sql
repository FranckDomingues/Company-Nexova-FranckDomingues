-- 0005 — reporting schema for the business performance pipeline (data/pipelines/pipeline.py).
--
-- Apply in one transaction (idempotent):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -1 -f infra/migrations/0005_reporting_schema.sql
--
-- - reporting.weekly_office_program_performance: the destination table, with the exact name, columns and
--   unique key of the data-pipelines BRIEFING §5. The upsert of the load stage relies on that unique key.
--   The extra CHECKs only reject rows the BRIEFING forbids (unknown office, mixed currency).
-- - reporting.pipeline_runs: run log + phase checkpoint + concurrency guard (PIPELINE_DESIGN.md §9–§10).
-- telemetry_events is never written by the pipeline; this migration does not touch it.

CREATE SCHEMA IF NOT EXISTS reporting;

create table if not exists reporting.weekly_office_program_performance (
  id uuid primary key default gen_random_uuid(),
  office text not null,
  programme_id text not null,
  week_start date not null,
  total_material_cost numeric not null default 0,
  kits_delivered_count integer not null default 0,
  shortage_events_count integer not null default 0,
  cost_variance_events_count integer not null default 0,
  currency text not null,
  computed_at timestamptz not null default now(),
  unique (office, programme_id, week_start)
);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_wopp_office_currency') THEN
        -- BRIEFING §7: never mix currencies; Valencia reports in EUR and Miami in USD.
        ALTER TABLE reporting.weekly_office_program_performance ADD CONSTRAINT ck_wopp_office_currency
            CHECK ((office = 'valencia' AND currency = 'EUR') OR (office = 'miami' AND currency = 'USD'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_wopp_week_start_monday') THEN
        ALTER TABLE reporting.weekly_office_program_performance ADD CONSTRAINT ck_wopp_week_start_monday
            CHECK (extract(isodow FROM week_start) = 1);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_wopp_non_negative') THEN
        ALTER TABLE reporting.weekly_office_program_performance ADD CONSTRAINT ck_wopp_non_negative
            CHECK (total_material_cost >= 0 AND kits_delivered_count >= 0
                   AND shortage_events_count >= 0 AND cost_variance_events_count >= 0);
    END IF;
END;
$$;

CREATE INDEX IF NOT EXISTS ix_wopp_week_start ON reporting.weekly_office_program_performance (week_start);

CREATE TABLE IF NOT EXISTS reporting.pipeline_runs (
    run_id               uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    pipeline_name        text        NOT NULL,
    prefect_flow_run_id  uuid        NULL,
    trigger              text        NOT NULL,
    requested_by         text        NULL,
    status               text        NOT NULL DEFAULT 'running',
    phase                text        NOT NULL DEFAULT 'start',
    started_at           timestamptz NOT NULL DEFAULT now(),
    finished_at          timestamptz NULL,
    heartbeat_at         timestamptz NOT NULL DEFAULT now(),
    window_start         date        NULL,
    window_end           date        NULL,
    events_extracted     integer     NOT NULL DEFAULT 0,
    events_deduplicated  integer     NOT NULL DEFAULT 0,
    events_rejected      integer     NOT NULL DEFAULT 0,
    rows_computed        integer     NOT NULL DEFAULT 0,
    rows_upserted        integer     NOT NULL DEFAULT 0,
    rows_removed         integer     NOT NULL DEFAULT 0,
    source_max_timestamp timestamptz NULL,
    reconciliation       jsonb       NULL,
    optional_steps       jsonb       NULL,
    error_message        text        NULL,
    error_details        jsonb       NULL,
    CONSTRAINT ck_pipeline_runs_trigger CHECK (trigger IN ('scheduled', 'manual', 'backfill')),
    CONSTRAINT ck_pipeline_runs_status  CHECK (status IN ('running', 'completed', 'failed')),
    CONSTRAINT ck_pipeline_runs_phase   CHECK (phase IN ('start', 'extract', 'transform', 'load', 'done'))
);

-- At most one active run per pipeline: a second trigger gets a unique violation (→ 409 in the API).
CREATE UNIQUE INDEX IF NOT EXISTS ux_pipeline_runs_one_running
    ON reporting.pipeline_runs (pipeline_name) WHERE status = 'running';
CREATE INDEX IF NOT EXISTS ix_pipeline_runs_latest ON reporting.pipeline_runs (pipeline_name, started_at DESC);

-- Same exposure rule as 0003/0004: no access through Supabase's Data API with the anon/authenticated keys.
ALTER TABLE reporting.weekly_office_program_performance ENABLE ROW LEVEL SECURITY;
ALTER TABLE reporting.pipeline_runs ENABLE ROW LEVEL SECURITY;
DO $$
DECLARE
    r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA reporting FROM %I', r);
            EXECUTE format('REVOKE USAGE ON SCHEMA reporting FROM %I', r);
        END IF;
    END LOOP;
END;
$$;
