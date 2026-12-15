# Nexova company-tools MCP server — development image. Build context: mcps/company-tools.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH

RUN pip install --no-cache-dir uv

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY company_tools/ ./company_tools/

USER 65534:65534
EXPOSE 8765
CMD ["python", "-m", "company_tools.server"]
