"""Prefect-free stand-ins for the few Prefect APIs pipeline.py uses (`--no-prefect` / PIPELINE_NO_PREFECT=1).

Why: on the small VPS the nightly cron job (task 14) runs the pipeline once a day with no Prefect server to
report to. Importing Prefect alone costs well over 100 MB of RAM and starts a temporary local server, so in this
mode Prefect is never imported and the environment only needs pandas, SQLAlchemy and psycopg
(data/pipelines/requirements-cron.txt).

Kept semantics (the ones the pipeline relies on):
  * retries with retry_delay_seconds (int or list) and retry_condition_fn — RunAlreadyRunning is never retried;
  * return_state=True returns a State with is_completed() / result() / message / type.value instead of raising;
  * get_run_logger() → a standard logger; runtime_flow_run.id → None (there is no Prefect flow run).
Ignored on purpose: caching (cache_policy, cache_key_fn, cache_expiration) — every run recomputes, as it should
for a once-a-day job — and the Prefect UI / run history (reporting.pipeline_runs and job_runs keep the record).
"""

from __future__ import annotations

import enum
import functools
import logging
import time
from types import SimpleNamespace
from typing import Any, Callable

NO_CACHE = None
runtime_flow_run = SimpleNamespace(id=None)
_logger = logging.getLogger("pipeline")


def get_run_logger() -> logging.Logger:
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    return _logger


class StateType(enum.Enum):
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class State:
    def __init__(self, value: Any = None, error: BaseException | None = None):
        self._value, self._error = value, error
        self.type = StateType.FAILED if error is not None else StateType.COMPLETED
        self.message = None if error is None else f"{error.__class__.__name__}: {error}"

    def is_completed(self) -> bool:
        return self._error is None

    def is_failed(self) -> bool:
        return self._error is not None

    def result(self, raise_on_failure: bool = True) -> Any:
        if self._error is not None:
            if raise_on_failure:
                raise self._error
            return self._error
        return self._value


def _delay(delays: int | float | list | None, attempt: int) -> float:
    if not delays:
        return 0
    if isinstance(delays, (list, tuple)):
        return delays[min(attempt, len(delays) - 1)]
    return delays


class _Runnable:
    """A @task or @flow: callable like the original function, plus `.fn` and `return_state=True`."""

    def __init__(self, fn: Callable, name: str | None = None, retries: int = 0, retry_delay_seconds=None,
                 retry_condition_fn: Callable | None = None, **_ignored):
        functools.update_wrapper(self, fn)
        self.fn, self.name = fn, name or fn.__name__
        self.retries, self.retry_delay_seconds, self.retry_condition_fn = retries, retry_delay_seconds, retry_condition_fn

    def __call__(self, *args, return_state: bool = False, **kwargs):
        attempt = 0
        while True:
            try:
                state = State(self.fn(*args, **kwargs))
                break
            except Exception as exc:  # BaseException (SIGTERM → SystemExit, Ctrl-C) is never retried nor wrapped
                state = State(error=exc)
                retryable = self.retry_condition_fn is None or self.retry_condition_fn(self, None, state)
                if attempt >= self.retries or not retryable:
                    break
                wait = _delay(self.retry_delay_seconds, attempt)
                get_run_logger().warning("%s failed (%s); retry %d/%d in %ss", self.name, state.message,
                                         attempt + 1, self.retries, wait)
                time.sleep(wait)
                attempt += 1
        return state if return_state else state.result()

    def serve(self, *_args, **_kwargs):
        raise RuntimeError("--serve needs Prefect: run without --no-prefect")


def _decorator(fn: Callable | None = None, **options):
    if fn is not None:
        return _Runnable(fn, **options)
    return lambda f: _Runnable(f, **options)


task = _decorator
flow = _decorator
