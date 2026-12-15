import asyncio
import importlib
import importlib.util
import logging
import os
import sys
import time

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.api.routes.incidents import router as incidents_router
from app.incidents.database import create_schema as create_incident_schema
from app.incidents.router import router as incident_manager_router
from app.routes.authentication import router as authentication_router
from app.routes.password import router as password_router
from app.routes.suppliers import router as suppliers_router
from app.routes.users import router as users_router
from app.routes.inventory import router as inventory_router
from app.routes.tasks import router as tasks_router
from app.routes.knowledge import router as knowledge_router
from app.celery_app import app as celery_app, queue_enabled
from app.telemetry.report import router as telemetry_report_router
from app.telemetry.router import router as telemetry_router
from app.inventory_models import Asset, AssetEntry, AssetExit  # register metadata before startup
from app.sql_database import get_engine
from sqlmodel import SQLModel


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Local auth/supplier use remains available without inventory credentials;
    # when DATABASE_URL is configured, initialize the registered schema at startup.
    if os.environ.get("DATABASE_URL", "").strip():
        SQLModel.metadata.create_all(get_engine())
    # Incident manager: its own store (SQLite by default, INCIDENTS_DATABASE_URL to override).
    create_incident_schema()
    # DEV-55: open the broker connection of the producer pool now, so the first POST /api/incidents/analyze
    # does not pay for it (measured: ~300 ms cold vs ~5 ms warm). A broker that is down only logs a warning:
    # that request will then answer 503.
    if queue_enabled():
        await asyncio.to_thread(_warm_up_producer)
    yield


def _warm_up_producer() -> None:
    import app.tasks.incident_analysis  # noqa: F401 - registers the task in this process

    try:
        with celery_app.producer_pool.acquire(block=True, timeout=5) as producer:
            producer.connection.ensure_connection(max_retries=1)
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("Task queue not reachable at startup: %s", type(exc).__name__)


app = FastAPI(
    lifespan=lifespan,
    title="Nexova Solutions API",
    version="0.2.0",
    description="Nexova company API, including the supplier directory.",
)

allowed_origins = [
    origin.strip()
    for origin in os.environ.get(
        "API_ALLOWED_ORIGINS",
        "http://127.0.0.1:5500,http://localhost:5500",
    ).split(",")
    if origin.strip()
]
# Incident dashboard in Codespaces: allow only the exact forwarded dashboard origin
# (port 5500); credentials are needed there for the private port-forwarding session.
codespace_name = os.getenv("CODESPACE_NAME")
forwarding_domain = os.getenv("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN")
if codespace_name and forwarding_domain:
    allowed_origins.append(f"https://{codespace_name}-5500.{forwarding_domain}")
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization"],
    allow_credentials=bool(codespace_name and forwarding_domain),
)

timing_logger = logging.getLogger("api.timing")
if not timing_logger.handlers:  # uvicorn configures only its own loggers
    _timing_handler = logging.StreamHandler()
    _timing_handler.setFormatter(logging.Formatter("%(levelname)s:     [timing] %(message)s"))
    timing_logger.addHandler(_timing_handler)
    timing_logger.setLevel(logging.INFO)
    timing_logger.propagate = False


@app.middleware("http")
async def timing_middleware(request: Request, call_next):
    """One log line per request (method, path, status, ms): the evidence for CACHING_REPORT.md."""
    start = time.perf_counter()
    response = await call_next(request)
    duration_ms = (time.perf_counter() - start) * 1000
    timing_logger.info("%s %s -> %s | %.1fms", request.method, request.url.path, response.status_code, duration_ms)
    # Opt-in header for local benchmarks only (scripts/bench_endpoints.py). Off by default and never in
    # production: per-request timings would let a client tell known from unknown e-mails on forgot-password.
    if os.environ.get("NEXOVA_SERVER_TIMING") == "1":
        response.headers["Server-Timing"] = f"app;dur={duration_ms:.1f}"
    return response


app.include_router(authentication_router)
app.include_router(password_router)
app.include_router(users_router)
app.include_router(suppliers_router)
app.include_router(inventory_router)
app.include_router(incidents_router)
app.include_router(incident_manager_router)
app.include_router(telemetry_router)
app.include_router(telemetry_report_router)
app.include_router(tasks_router)
app.include_router(knowledge_router)


def _reporting_router():
    """services/reporting/router.py (business reporting pipeline endpoints), loaded by file path like
    services/telemetry/analysis.py: services/ is not an installed package. It imports neither Prefect nor Pandas.
    The production API image does not ship it (the pipeline runs in its own environment): no router then."""
    path = Path(__file__).resolve().parents[2] / "reporting" / "router.py"
    if not path.is_file():
        logging.getLogger(__name__).info("services/reporting not present in this image: reporting endpoints disabled")
        return None
    spec = importlib.util.spec_from_file_location("nexova_services_reporting", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("services/reporting/router.py unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.router


_reporting = _reporting_router()
if _reporting is not None:
    app.include_router(_reporting)


def _agent_router():
    """services/agent/ (task 21, LangGraph): loaded by file path as the package `nexova_agent`. The agent graph is
    compiled here, once, at start-up: a structural error (AgentGraphError) stops the API instead of failing later.
    Absent from the production image (the Dockerfile copies only api/ and telemetry/), like services/reporting."""
    package = Path(__file__).resolve().parents[2] / "agent" / "__init__.py"
    if not package.is_file():
        logging.getLogger(__name__).info("services/agent not present in this image: agent endpoints disabled")
        return None
    spec = importlib.util.spec_from_file_location("nexova_agent", package, submodule_search_locations=[str(package.parent)])
    if spec is None or spec.loader is None:
        raise RuntimeError("services/agent unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    from nexova_agent.pipeline import PipelineUnavailable

    try:
        return importlib.import_module("nexova_agent.router").router
    except PipelineUnavailable as exc:
        logging.getLogger(__name__).warning("agent endpoints disabled: %s", exc)
        return None


_agent = _agent_router()
if _agent is not None:
    app.include_router(_agent)


class HealthStatus(BaseModel):
    status: str


@app.get("/health", tags=["Health"], response_model=HealthStatus)
def health_check() -> dict[str, str]:
    return {"status": "ok"}
