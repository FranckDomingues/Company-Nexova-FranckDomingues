# Nexova company API (FastAPI) — development image.
# Build context: /services. Compose bind-mounts ./services and ./scripts over /repo so code changes
# reload without rebuilding (scripts/analyze.py is imported by the incident-analysis router).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# uv installs the pinned dependencies exported from services/api/uv.lock.
RUN pip install --no-cache-dir uv

WORKDIR /repo/services
COPY requirements.txt .
RUN uv pip install --system --no-cache -r requirements.txt

COPY api/ ./api/
COPY telemetry/ ./telemetry/
COPY reporting/ ./reporting/
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

WORKDIR /repo/services/api
EXPOSE 8000
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]
