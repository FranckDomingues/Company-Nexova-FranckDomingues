"""Keep ordinary tests away from inherited developer/production DB credentials."""

import pytest


@pytest.fixture(autouse=True)
def prevent_ambient_database_url(request, monkeypatch):
    """Only opt-in PostgreSQL integration tests may use the local URL."""
    if request.node.get_closest_marker("postgres_integration") is None:
        monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.fixture(autouse=True)
def clear_response_caches():
    """The TTL caches are process-wide; each test starts (and ends) with them empty."""
    from app import cache

    cache.clear_all()
    yield
    cache.clear_all()
