"""Nexova incident analysis HTTP endpoint."""

import asyncio
import csv
import importlib.util
import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException
from app.api.routes.incident_results import save_result
from app.notifications.incident_webhook import (
    HttpIncidentWebhookAdapter,
    IncidentResultNotification,
)

_PUBLIC_HTTP_MESSAGES = {
    400: "The request could not be processed.",
    401: "Authentication is required.",
    403: "You are not allowed to perform this action.",
    404: "The requested resource was not found.",
    413: "The uploaded file is too large.",
}


class SanitizedErrorRoute(APIRoute):
    """EH-01 error contract for the incident-analysis endpoints only.

    Responses are `{"error": {"code", "message"}}` and never echo validation input, exception text or
    paths. It is scoped to this router so the rest of the API (auth, suppliers, inventory) keeps the
    `detail` messages its backoffice views display.
    """

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request):
            try:
                return await original(request)
            except RequestValidationError:
                return JSONResponse(
                    status_code=422,
                    content={"error": {"code": "validation_error", "message": "Request validation failed."}},
                )
            except StarletteHTTPException as exc:
                return JSONResponse(
                    status_code=exc.status_code,
                    content={"error": {"code": f"http_{exc.status_code}", "message": _PUBLIC_HTTP_MESSAGES.get(exc.status_code, "The request could not be completed.")}},
                    headers=exc.headers,
                )
            except Exception as exc:  # noqa: BLE001 - sanitized on purpose
                logging.getLogger("nexova.api").error("Unhandled API error: %s", type(exc).__name__)
                return JSONResponse(
                    status_code=500,
                    content={"error": {"code": "internal_error", "message": "An unexpected error occurred. Please try again."}},
                )

        return handler


router = APIRouter(prefix="/api/incidents", tags=["Incidents"], route_class=SanitizedErrorRoute)

ROOT = Path(__file__).resolve().parents[5]
ANALYZER_PATH = ROOT / "scripts" / "analyze.py"

spec = importlib.util.spec_from_file_location(
    "nexova_incident_analyzer", ANALYZER_PATH
)
if spec is None or spec.loader is None:
    raise RuntimeError("Incident analyzer unavailable")

analyzer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(analyzer)

MAX_UPLOAD_BYTES = 100 * 1024 * 1024


class IncidentAnalysisResult(BaseModel):
    """CSV analysis outcome: counts, aggregate metrics and the id used to export them.
    `metrics` keys are produced by scripts/analyze.py (e.g. "status_percentage:OPEN"), so they stay a typed map."""

    analysis_id: str
    total: int
    valid: int
    invalid: int
    metrics: dict[str, int | float | str]
    notification: Literal["delivered", "disabled", "failed"]


@router.post("/analyze", response_model=IncidentAnalysisResult)
async def analyze_incidents(file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=400,
            detail="A CSV file is required",
        )

    try:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "incidents.csv"
            total_bytes = 0

            with path.open("wb") as output:
                while chunk := await file.read(1024 * 1024):
                    total_bytes += len(chunk)
                    if total_bytes > MAX_UPLOAD_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail="CSV file exceeds upload limit",
                        )
                    output.write(chunk)

            if total_bytes == 0:
                raise HTTPException(
                    status_code=400,
                    detail="CSV file is empty",
                )

            summary = analyzer.analyze(path)
            results = dict(analyzer.metrics(summary))

            analysis_id = save_result(results)

            # Notification is optional and never changes the analysis outcome.
            delivery = await asyncio.to_thread(
                HttpIncidentWebhookAdapter().deliver,
                IncidentResultNotification(
                    analysis_id=analysis_id,
                    total_records=int(summary["total"]),
                    valid_records=int(summary["valid"]),
                    invalid_records=int(summary["invalid"]),
                    average_satisfaction=results.get("average_satisfaction"),
                ),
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

    except (ValueError, UnicodeError, csv.Error) as exc:
        raise HTTPException(
            status_code=400,
            detail="Invalid CSV structure or content",
        ) from None
    except OSError as exc:
        # Keep filesystem details out of client responses; retain only the error class server-side.
        logging.getLogger(__name__).error("Incident upload I/O failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=500,
            detail="Unable to process the uploaded file. Please try again.",
        ) from None
    finally:
        await file.close()


@router.get(
    "/results/export",
    response_model=None,
    response_class=StreamingResponse,
    responses={200: {"content": {"text/csv": {}}, "description": "CSV with `metric,value` rows"}},
)
def export_incident_results(analysis_id: str):
    """Export aggregate metrics for a specific analysis."""
    import io

    from app.api.routes.incident_results import get_result

    result = get_result(analysis_id)

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Analysis not found",
        )

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["metric", "value"])
    writer.writerows(result.items())
    output.seek(0)

    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="results.csv"'
        },
    )
