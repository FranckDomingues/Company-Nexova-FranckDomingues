"""Temporary storage for aggregate incident results (read by GET /api/incidents/results/export).

Without a queue (REDIS_URL empty) the results live in this process's memory, as before. With the queue
(ticket DEV-55) the analysis runs in a Celery worker, a different process, so the results go to the same Redis
the API and the worker share: one key per analysis, expiring after RESULT_TTL_SECONDS.
"""

import json
import os
from collections import OrderedDict
from threading import Lock
from uuid import uuid4

MAX_RESULTS = 100
RESULT_TTL_SECONDS = 24 * 3600
REDIS_KEY = "nexova:incident_result:{}"

_results = OrderedDict()
_lock = Lock()
_redis = None


def _redis_client():
    """The shared Redis when REDIS_URL is set, otherwise None (in-memory store)."""
    global _redis
    url = os.getenv("REDIS_URL", "").strip()
    if not url:
        return None
    if _redis is None:
        import redis  # installed with celery[redis]

        _redis = redis.Redis.from_url(url, socket_timeout=5, socket_connect_timeout=5)
    return _redis


def save_result(metrics):
    analysis_id = uuid4().hex
    client = _redis_client()
    if client is not None:
        client.set(REDIS_KEY.format(analysis_id), json.dumps(dict(metrics)), ex=RESULT_TTL_SECONDS)
        return analysis_id

    with _lock:
        _results[analysis_id] = dict(metrics)

        while len(_results) > MAX_RESULTS:
            _results.popitem(last=False)

    return analysis_id


def get_result(analysis_id):
    client = _redis_client()
    if client is not None:
        raw = client.get(REDIS_KEY.format(analysis_id))
        return json.loads(raw) if raw is not None else None

    with _lock:
        result = _results.get(analysis_id)
        return dict(result) if result is not None else None
