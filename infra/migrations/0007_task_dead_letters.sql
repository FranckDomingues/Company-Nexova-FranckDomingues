-- 0007 — public.task_dead_letters: Dead Letter Queue of the Celery tasks (ticket DEV-55).
--
-- LOCAL PostgreSQL ONLY (decision of task 15): the worker writes here through DLQ_DATABASE_URL. Not applied to
-- Supabase; app/dead_letters.py refuses a Supabase host.
--   psql "$DLQ_DATABASE_URL" -v ON_ERROR_STOP=1 -1 -f infra/migrations/0007_task_dead_letters.sql
--
-- One row per task that could not be processed: retries exhausted (max_retries=3 → 4 attempts) or a permanent
-- error. task_args holds the message arguments, which are identifiers only (an upload_id), never file contents.

CREATE TABLE IF NOT EXISTS public.task_dead_letters (
    id            bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    task_id       text        NOT NULL,
    task_name     text        NOT NULL,
    attempt       integer     NOT NULL,                -- attempt that failed last (1 = first execution)
    max_retries   integer     NOT NULL,
    reason        text        NOT NULL,
    error_message text        NOT NULL,                -- full error: exception class and message
    task_args     text        NOT NULL,                -- JSON of the message arguments (references only)
    failed_at     timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ux_task_dead_letters_task_id UNIQUE (task_id),   -- a redelivered message is recorded once
    CONSTRAINT ck_task_dead_letters_reason CHECK (reason IN ('max_retries_exceeded', 'non_retryable')),
    CONSTRAINT ck_task_dead_letters_attempt CHECK (attempt >= 1 AND attempt <= max_retries + 1)
);

CREATE INDEX IF NOT EXISTS ix_task_dead_letters_failed_at ON public.task_dead_letters (failed_at DESC);

-- Same exposure model as job_runs (0006): RLS on, nothing for anon/authenticated if those roles exist.
ALTER TABLE public.task_dead_letters ENABLE ROW LEVEL SECURITY;
DO $$
DECLARE
    role_name text;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON public.task_dead_letters FROM %I', role_name);
        END IF;
    END LOOP;
END;
$$;
