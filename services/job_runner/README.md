# `services/job_runner`

State of the scheduled background jobs in `public.job_runs` (migration `infra/migrations/0006_job_runs.sql`).
Used by `scripts/nightly_export.py` (job `nightly_export`, ticket DEV-53). SQLAlchemy only: it never imports
FastAPI, so a cron process can use it without loading the API.

| Function | What it does |
|---|---|
| `create_run(engine, job_name, target_date)` | New row in `pending`; returns its id |
| `start_run(engine, run_id)` | `pending → processing`. Raises `LockHeld` if another run of the job is `processing` (partial unique index `ux_job_runs_one_processing`: the state is the lock) |
| `finish_run(engine, run_id, details)` | `processing → completed` |
| `fail_run(engine, run_id, error, details)` | `pending/processing → failed` with the error message |
| `has_processing_lock(engine, job_name)` | Is a run of the job `processing` now? |
| `has_completed_for_date(engine, job_name, target_date)` | Per-day idempotency check |
| `mark_stale_runs(engine, job_name, stale_after)` | Closes as `failed` the `processing` rows of a process that was killed (SIGKILL, reboot) |
| `get_run`, `list_runs` | Reads |

`job_runs` is not `reporting.pipeline_runs`. `job_runs` records the nightly orchestration: the CSV export, the
pipeline subprocess, the lock and the idempotency. `pipeline_runs` is the log the ETL writes about itself.

Tests: `services/api/tests/test_nightly_export.py` (SQLite, runs in CI). Evidence against PostgreSQL:
`docs/evidence/ai-eng-cronjobs/`.
