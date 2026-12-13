"""data/pipelines/reporting_store.database_url: the URL Supabase hands out must work in the pipeline env."""
import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("nexova_reporting_store_url", REPO / "data" / "pipelines" / "reporting_store.py")
store = importlib.util.module_from_spec(spec)
spec.loader.exec_module(store)


@pytest.mark.parametrize("raw", ["postgresql://u:p@db.example.com:6543/postgres",
                                 "postgres://u:p@db.example.com:6543/postgres",
                                 "postgresql+psycopg2://u:p@db.example.com:6543/postgres",
                                 "postgresql+psycopg://u:p@db.example.com:6543/postgres"])
def test_plain_postgres_urls_use_psycopg3_and_tls(raw):
    url = store.database_url(raw)
    assert url.drivername == "postgresql+psycopg"  # never psycopg2, which neither environment installs
    assert url.query["sslmode"] == "require"


def test_non_postgres_urls_are_refused():
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        store.database_url("sqlite:///x.db")
