-- 0006 — public.job_runs: state of the nightly background jobs (PostgreSQL / Supabase).
--
-- Apply in one transaction (idempotent):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -1 -f infra/migrations/0006_job_runs.sql
--
-- One row per execution of a scheduled script (today: scripts/nightly_export.py, job_name 'nightly_export').
-- State machine: pending → processing → completed | failed (services/job_runner).
-- NOT reporting.pipeline_runs (0005): job_runs is the nightly orchestration layer (CSV export, launching the
-- pipeline subprocess, lock and per-day idempotency); pipeline_runs is the ETL's own run log, written by the
-- pipeline subprocess itself. Different layers, different tables.

CREATE TABLE IF NOT EXISTS public.job_runs (
    id            bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_name      text        NOT NULL,
    target_date   date        NOT NULL,                 -- the day the job works on: per-day idempotency
    status        text        NOT NULL DEFAULT 'pending',
    started_at    timestamptz,                          -- set on pending → processing
    finished_at   timestamptz,                          -- set on processing → completed | failed
    error_message text,
    details       jsonb,                                -- what the run did: csv path/rows, pipeline exit code, skips
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_job_runs_status CHECK (status IN ('pending', 'processing', 'completed', 'failed')),
    CONSTRAINT ck_job_runs_finished CHECK ((status IN ('completed', 'failed')) = (finished_at IS NOT NULL))
);

-- Idempotency lookups: "is there a completed run of this job for this target_date?"
CREATE INDEX IF NOT EXISTS ix_job_runs_job_target_date ON public.job_runs (job_name, target_date);

-- The 'processing' state IS the lock: at most one processing row per job. Two instances racing to take it
-- both try to move their row to 'processing'; the database lets exactly one win (no separate lock table).
CREATE UNIQUE INDEX IF NOT EXISTS ux_job_runs_one_processing ON public.job_runs (job_name) WHERE status = 'processing';

-- Same exposure model as telemetry_events (0003) and the inventory (0004): RLS on, nothing for anon/authenticated.
ALTER TABLE public.job_runs ENABLE ROW LEVEL SECURITY;
DO $$
DECLARE
    role_name text;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON public.job_runs FROM %I', role_name);
        END IF;
    END LOOP;
END;
$$;
