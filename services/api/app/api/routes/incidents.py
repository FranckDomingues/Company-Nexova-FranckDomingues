"""Nexova incident analysis HTTP endpoint."""

import asyncio
import csv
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
from app.celery_app import queue_enabled
from app.incident_analysis import analyze_file, analyzer  # noqa: F401 - analyzer kept here for patching in tests
from app.incident_uploads import new_upload_id, upload_path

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


class TaskAccepted(BaseModel):
    task_id: str


async def _store_upload(file: UploadFile, path: Path) -> None:
    """Stream the upload to `path` (1 MB chunks) enforcing the size limit; 400 if empty, 413 if too large."""
    total_bytes = 0
    with path.open("wb") as output:
        while chunk := await file.read(1024 * 1024):
            total_bytes += len(chunk)
            if total_bytes > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="CSV file exceeds upload limit")
            output.write(chunk)
    if total_bytes == 0:
        raise HTTPException(status_code=400, detail="CSV file is empty")


async def _enqueue_analysis(file: UploadFile) -> JSONResponse:
    """DEV-55: keep the file in the shared upload dir and enqueue only its id → 202 {"task_id"} at once."""
    from app.tasks.incident_analysis import analyze_incident_upload

    upload_id = new_upload_id()
    path = upload_path(upload_id)
    try:
        await _store_upload(file, path)
        task = await asyncio.to_thread(analyze_incident_upload.apply_async, kwargs={"upload_id": upload_id})
    except HTTPException:
        path.unlink(missing_ok=True)
        raise
    except Exception as exc:  # noqa: BLE001 - broker down: nothing was queued, nothing must stay on disk
        path.unlink(missing_ok=True)
        logging.getLogger(__name__).error("Incident analysis could not be queued: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="The analysis queue is unavailable") from None
    return JSONResponse(status_code=202, content={"task_id": task.id})


@router.post(
    "/analyze",
    response_model=IncidentAnalysisResult,
    responses={202: {"model": TaskAccepted, "description": "Queued (REDIS_URL set): poll GET /tasks/{task_id}"}},
)
async def analyze_incidents(file: UploadFile = File(...)):
    """With the queue (REDIS_URL): 202 {"task_id"} immediately, the worker analyses. Without it: 200 with the
    analysis, computed in this request as before."""
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=400,
            detail="A CSV file is required",
        )

    if queue_enabled():
        try:
            return await _enqueue_analysis(file)
        finally:
            await file.close()

    try:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "incidents.csv"
            await _store_upload(file, path)
            return await asyncio.to_thread(analyze_file, path)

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
