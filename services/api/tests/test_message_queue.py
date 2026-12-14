"""DEV-55 — async incident analysis with Celery (no Redis needed: these tests run in CI).

The queue is switched on with a REDIS_URL value, but the task runs eagerly (task_always_eager) with Celery's
in-memory result backend, the shared result store is a dict-backed fake, and the DLQ is SQLite. The real
Redis + worker + Flower run is in docs/evidence/ai-eng-message-queue/.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app import dead_letters
from app.api.routes import incident_results
from app.celery_app import app as celery_app
from app.main import app
from app.tasks import incident_analysis as tasks

CSV = (Path(__file__).resolve().parents[3] / "data" / "raw" / "incidents-nexova.csv").read_bytes()
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class FakeRedis:
    def __init__(self):
        self.data = {}

    def set(self, key, value, ex=None):
        self.data[key] = value

    def get(self, key):
        return self.data.get(key)


@pytest.fixture
def queue(monkeypatch, tmp_path):
    """Queue enabled, eager execution, uploads in tmp, DLQ in SQLite, shared result store faked."""
    monkeypatch.setenv("REDIS_URL", "redis://queue-under-test:6379/0")
    monkeypatch.setenv("INCIDENT_UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.delenv("INCIDENT_TASK_FAIL_ATTEMPTS", raising=False)
    monkeypatch.delenv("NEXOVA_INCIDENT_WEBHOOK_ENABLED", raising=False)
    fake = FakeRedis()
    monkeypatch.setattr(incident_results, "_redis_client", lambda: fake)
    engine = create_engine(f"sqlite:///{tmp_path / 'dlq.db'}")
    dead_letters.metadata.create_all(engine)
    monkeypatch.setattr(dead_letters, "_engine", engine)
    monkeypatch.setitem(celery_app.conf, "task_always_eager", True)
    monkeypatch.setitem(celery_app.conf, "task_eager_propagates", False)
    monkeypatch.setitem(celery_app.conf, "task_store_eager_result", True)
    return {"uploads": tmp_path / "uploads", "engine": engine, "redis": fake}


def post_csv(client, content=CSV, name="incidents.csv"):
    return client.post("/api/incidents/analyze", files={"file": (name, content, "text/csv")})


def test_analyze_enqueues_only_the_upload_id_and_answers_202(queue, monkeypatch):
    sent = {}

    class Sent:
        id = "6f0c2a0e-2d5b-4c55-9a59-9e0f3f1d7b11"

    def fake_apply_async(*, kwargs):
        sent.update(kwargs)
        return Sent()

    monkeypatch.setattr(tasks.analyze_incident_upload, "apply_async", fake_apply_async)
    response = post_csv(TestClient(app))
    assert response.status_code == 202 and response.json() == {"task_id": Sent.id}
    # The message is a reference, never the data: one 32-hex id, a few dozen bytes for a CSV of any size.
    assert list(sent) == ["upload_id"] and re.fullmatch(r"[0-9a-f]{32}", sent["upload_id"])
    assert len(json.dumps(sent)) < 64
    stored = queue["uploads"] / f"{sent['upload_id']}.csv"
    assert stored.read_bytes() == CSV


def test_full_lifecycle_success_result_and_export(queue):
    client = TestClient(app)
    task_id = post_csv(client).json()["task_id"]
    assert UUID.match(task_id)
    body = client.get(f"/tasks/{task_id}").json()
    assert body["status"] == "success" and body["task_id"] == task_id
    assert body["result"]["total"] == 100 and body["result"]["notification"] == "disabled"
    # The worker stored the metrics in the shared store, so the API process can export them.
    export = client.get("/api/incidents/results/export", params={"analysis_id": body["result"]["analysis_id"]})
    assert export.status_code == 200 and export.text.startswith("metric,value")
    assert list(queue["uploads"].iterdir()) == []  # analysed upload removed


def test_unknown_task_is_pending_and_malformed_id_is_404(queue):
    client = TestClient(app)
    assert client.get("/tasks/0b9a3c1e-0000-4000-8000-000000000000").json()["status"] == "pending"
    assert client.get("/tasks/not-a-task").status_code == 404


def test_retries_use_exponential_backoff_then_succeed(queue, monkeypatch, caplog):
    monkeypatch.setenv("INCIDENT_TASK_FAIL_ATTEMPTS", "2")
    assert [tasks.retry_countdown(n) for n in range(3)] == [5, 10, 20]  # never an immediate retry
    caplog.set_level(logging.INFO, logger="nexova.tasks")
    client = TestClient(app)
    task_id = post_csv(client).json()["task_id"]
    assert client.get(f"/tasks/{task_id}").json()["status"] == "success"
    retries = [r.getMessage() for r in caplog.records if "state=RETRY" in r.getMessage()]
    assert len(retries) == 2
    assert "attempt=1/4" in retries[0] and "next_attempt_in_s=5" in retries[0]
    assert "attempt=2/4" in retries[1] and "next_attempt_in_s=10" in retries[1]
    success = [r.getMessage() for r in caplog.records if "state=SUCCESS" in r.getMessage()]
    assert len(success) == 1 and "attempt=3/4" in success[0] and f"task_id={task_id}" in success[0]
    assert "duration_ms=" in success[0]
    assert dead_letters.get_dead_letter(task_id) is None


def test_after_max_retries_the_task_lands_in_the_dlq(queue, monkeypatch, caplog):
    monkeypatch.setenv("INCIDENT_TASK_FAIL_ATTEMPTS", "99")
    caplog.set_level(logging.INFO, logger="nexova.tasks")
    client = TestClient(app)
    task_id = post_csv(client).json()["task_id"]
    body = client.get(f"/tasks/{task_id}").json()
    assert body == {"task_id": task_id, "status": "failure", "result": {"error": "processing_failed"}}
    letter = dead_letters.get_dead_letter(task_id)
    assert letter["attempt"] == 4 and letter["max_retries"] == 3 and letter["reason"] == "max_retries_exceeded"
    assert letter["error_message"].startswith("TransientTaskError: injected transient failure on attempt 4")
    assert json.loads(letter["task_args"]).keys() == {"upload_id"} and letter["failed_at"] is not None
    failure = [r for r in caplog.records if "state=FAILURE" in r.getMessage()]
    assert len(failure) == 1 and "error=TransientTaskError: injected" in failure[0].getMessage()
    assert failure[0].exc_info is not None  # full traceback in the worker log
    assert len([r for r in caplog.records if "state=RETRY" in r.getMessage()]) == 3


def test_invalid_csv_goes_to_the_dlq_without_retrying(queue, caplog):
    caplog.set_level(logging.INFO, logger="nexova.tasks")
    client = TestClient(app)
    task_id = post_csv(client, content=b"not,the,expected,header\n1,2,3,4\n").json()["task_id"]
    assert client.get(f"/tasks/{task_id}").json()["result"] == {"error": "invalid_csv"}
    letter = dead_letters.get_dead_letter(task_id)
    assert letter["attempt"] == 1 and letter["reason"] == "non_retryable"
    assert not [r for r in caplog.records if "state=RETRY" in r.getMessage()]


def test_dead_letter_is_recorded_once_per_task(queue):
    args = ("t-1", tasks.TASK_NAME, 4, 3, "max_retries_exceeded", "boom", {"upload_id": "a" * 32})
    assert dead_letters.record_dead_letter(*args) is True
    assert dead_letters.record_dead_letter(*args) is False  # redelivered message: no duplicate row


def test_dlq_refuses_supabase(monkeypatch):
    monkeypatch.setattr(dead_letters, "_engine", None)
    monkeypatch.setenv("DLQ_DATABASE_URL", "postgresql+psycopg://u:p@aws-0-eu-west-1.pooler.supabase.com:6543/postgres")
    with pytest.raises(dead_letters.DeadLetterStoreUnavailable):
        dead_letters.dlq_engine()


def test_broker_down_answers_503_and_leaves_no_upload(queue, monkeypatch):
    def broken(**_kwargs):
        raise ConnectionError("redis unreachable")

    monkeypatch.setattr(tasks.analyze_incident_upload, "apply_async", broken)
    response = post_csv(TestClient(app))
    assert response.status_code == 503
    assert "redis" not in response.text.lower()
    assert list(queue["uploads"].iterdir()) == []


def test_without_redis_the_endpoint_stays_synchronous(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    client = TestClient(app)
    response = post_csv(client)
    assert response.status_code == 200 and response.json()["total"] == 100
    assert client.get("/tasks/0b9a3c1e-0000-4000-8000-000000000000").status_code == 503


def test_producer_consumer_rules_are_configured():
    conf = celery_app.conf
    assert conf.task_acks_late and conf.task_reject_on_worker_lost  # ACK only after success
    assert conf.task_soft_time_limit == 120 and conf.task_time_limit == 150  # every task has a timeout
    assert conf.worker_prefetch_multiplier == 1 and conf.task_track_started
    assert tasks.analyze_incident_upload.max_retries == 3


def test_upload_ids_cannot_escape_the_upload_dir(queue):
    from app.incident_uploads import upload_path

    with pytest.raises(ValueError):
        upload_path("../../etc/passwd")
