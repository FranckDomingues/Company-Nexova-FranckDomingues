#!/usr/bin/env python3
"""Synthetic load data for performance measurement (CACHING_REPORT.md). NOT business data.

Fills an incident store and a supplier store with realistic-looking but clearly synthetic rows, so that
timing measurements reflect real volume. Targets must be given explicitly and must be new/temporary:
the script refuses the default development stores and never touches production.

    uv run --project services/api python scripts/seed_load.py \
        --incidents-db sqlite:////tmp/nexova-load/incidents.db \
        --suppliers-db /tmp/nexova-load/suppliers.json --incidents 20000 --suppliers 2000
"""
from __future__ import annotations

import argparse
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

from sqlalchemy import create_engine, func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from tinydb import TinyDB  # noqa: E402

from app.incidents.database import Base  # noqa: E402
from app.incidents.models import Branch, IncidentCategory, IncidentOrigin, IncidentStatus  # noqa: E402
from app.incidents.orm import IncidentRecord  # noqa: E402
from app.models import Country, SupplierCategory, SupplierCreate, SupplierStatus  # noqa: E402

DEFAULT_DEV_STORES = {
    (ROOT / "services" / "api" / "data" / "suppliers.json").resolve(),
    (ROOT / "services" / "api" / "data" / "incidents.db").resolve(),
}

TITLES = {
    IncidentCategory.TECHNICAL_FAILURE: ["ATS sync failed", "VPN access down", "Laptop will not boot", "Email bounce loop"],
    IncidentCategory.PROCESS_ERROR: ["Duplicate invoice issued", "Offer letter sent twice", "Payroll cut-off missed"],
    IncidentCategory.CLIENT_COMPLAINT: ["Shortlist delivered late", "Client unhappy with candidate fit"],
    IncidentCategory.CANDIDATE_ISSUE: ["Candidate no-show", "Reference check pending"],
    IncidentCategory.STAFF_ISSUE: ["Onboarding checklist incomplete", "Shift coverage gap"],
    IncidentCategory.SLA_BREACH: ["First response SLA exceeded", "Placement SLA at risk"],
    IncidentCategory.DATA_QUALITY: ["Duplicated candidate profile", "Missing contract end date"],
    IncidentCategory.OTHER: ["Facilities request", "General enquiry"],
}


def _refuse_default(path: Path) -> None:
    if path.resolve() in DEFAULT_DEV_STORES:
        raise SystemExit(f"Refusing to seed the default development store {path}; pass a temporary path.")


def seed_incidents(url: str, count: int, rng: random.Random) -> int:
    if url.startswith("sqlite:///"):
        _refuse_default(Path(url.removeprefix("sqlite:///")))
    else:
        raise SystemExit("Load data goes only to a local SQLite file (sqlite:///...).")
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    now = datetime.now(timezone.utc)
    statuses = list(IncidentStatus)
    weights = [0.35, 0.2, 0.35, 0.1]
    with Session(engine) as session:
        rows = []
        for i in range(count):
            category = rng.choice(list(IncidentCategory))
            created = now - timedelta(minutes=rng.randint(0, 60 * 24 * 540))
            title = rng.choice(TITLES[category])
            rows.append(IncidentRecord(
                title=f"{title} #{i + 1}",
                description=f"[synthetic load data] {title.lower()} reported via {rng.choice(['portal', 'email', 'phone'])}; "
                            f"ticket {rng.randint(10000, 99999)}. " + "Context notes. " * rng.randint(2, 12),
                category=category.value, status=rng.choices(statuses, weights)[0].value,
                origin=rng.choice(list(IncidentOrigin)).value, branch=rng.choice(list(Branch)).value,
                created_at=created, updated_at=created + timedelta(hours=rng.randint(0, 72)),
            ))
        session.add_all(rows)
        session.commit()
        return session.scalar(select(func.count()).select_from(IncidentRecord))


def seed_suppliers(path: Path, count: int, rng: random.Random) -> int:
    _refuse_default(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = TinyDB(path)
    table = db.table("suppliers")
    categories = list(SupplierCategory)
    for i in range(count):
        country = rng.choice(list(Country))
        record = SupplierCreate(
            name=f"Synthetic supplier {i + 1:05d}",
            country=country,
            categories=rng.sample(categories, rng.randint(1, 3)),
            monthly_rate=round(rng.uniform(50, 5000), 2),
            currency="EUR" if country is Country.SPAIN else "USD",
            status=rng.choices(list(SupplierStatus), [0.85, 0.15])[0],
            contract_renewal_date=(datetime(2027, 1, 1) + timedelta(days=rng.randint(0, 720))).strftime("%Y-%m-%d"),
            contact_email=f"supplier{i + 1:05d}@example.invalid",
            notes="[synthetic load data] " + "Contract notes. " * rng.randint(1, 8),
        ).model_dump(mode="json")
        record["updated_at"] = datetime.now(timezone.utc).isoformat()
        doc_id = table.insert(record)
        table.update({"id": doc_id}, doc_ids=[doc_id])
    total = len(table)
    db.close()
    return total


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--incidents-db", required=True, help="sqlite:///<temporary file>")
    parser.add_argument("--suppliers-db", required=True, type=Path, help="temporary TinyDB JSON file")
    parser.add_argument("--incidents", type=int, default=20000)
    parser.add_argument("--suppliers", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=2026)
    args = parser.parse_args()
    rng = random.Random(args.seed)
    print(f"incidents: {seed_incidents(args.incidents_db, args.incidents, rng)} rows")
    print(f"suppliers: {seed_suppliers(args.suppliers_db, args.suppliers, rng)} rows")


if __name__ == "__main__":
    main()
