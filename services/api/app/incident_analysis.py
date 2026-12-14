"""Incident CSV analysis — the heavy operation behind POST /api/incidents/analyze (ticket DEV-55).

One implementation, two callers:
  * the Celery worker (app/tasks/incident_analysis.py) when the queue is enabled (REDIS_URL set): the API only
    stores the upload and enqueues its upload_id;
  * the API process itself when there is no queue (REDIS_URL empty: CI, the current VPS stack), as before.

No FastAPI here, so the worker never loads the web application.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

from app.api.routes.incident_results import save_result
from app.notifications.incident_webhook import HttpIncidentWebhookAdapter, IncidentResultNotification

ROOT = Path(__file__).resolve().parents[3]
ANALYZER_PATH = ROOT / "scripts" / "analyze.py"

_spec = importlib.util.spec_from_file_location("nexova_incident_analyzer", ANALYZER_PATH)
if _spec is None or _spec.loader is None:
    raise RuntimeError("Incident analyzer unavailable")
analyzer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(analyzer)


def analyze_file(path: Path) -> dict[str, Any]:
    """Analyse a stored CSV, keep its aggregate metrics (export) and notify the webhook (optional).

    Raises ValueError / UnicodeError / csv.Error for an invalid CSV and OSError when the file cannot be read.
    Returns the IncidentAnalysisResult payload: analysis_id, total, valid, invalid, metrics, notification.
    """
    summary = analyzer.analyze(path)
    results = dict(analyzer.metrics(summary))
    analysis_id = save_result(results)

    # Notification is optional and never changes the analysis outcome.
    delivery = HttpIncidentWebhookAdapter().deliver(
        IncidentResultNotification(
            analysis_id=analysis_id,
            total_records=int(summary["total"]),
            valid_records=int(summary["valid"]),
            invalid_records=int(summary["invalid"]),
            average_satisfaction=results.get("average_satisfaction"),
        )
    )
    return {
        "analysis_id": analysis_id,
        "total": summary["total"],
        "valid": summary["valid"],
        "invalid": summary["invalid"],
        "metrics": results,
        "notification": "delivered" if delivery.delivered else (
            "disabled" if delivery.category.value == "disabled" else "failed"
        ),
    }
