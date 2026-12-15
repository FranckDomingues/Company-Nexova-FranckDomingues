"""Demo inventory for a LOCAL PostgreSQL (Codespaces / docker), so query_inventory has real data without Supabase.

Creates the inventory tables from the API's SQLModel models and inserts 6 demo products with inbound/outbound orders
(idempotent: products whose SKU exists are skipped). Refuses any DATABASE_URL whose host is not local — it can never
write to Supabase. Run with the API environment:

    cd services/api && env -u VIRTUAL_ENV uv run python ../../mcps/company-tools/scripts/seed_demo_inventory.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "services" / "api"))

from sqlalchemy import select  # noqa: E402
from sqlmodel import Session, SQLModel  # noqa: E402

from app.inventory_models import Asset, AssetEntry, AssetExit  # noqa: E402
from app.sql_database import database_url_from_environment, get_engine  # noqa: E402

LOCAL_HOSTS = {"localhost", "127.0.0.1", "postgres", "demo-postgres", "host.docker.internal"}
DEMO_USER = "00000000-0000-4000-8000-000000000001"
PRODUCTS = [  # name, sku, category, office, programme_id, min_stock, inbound, outbound
    ("Kit de formación Excel avanzado", "KIT-XL-VLC", "training_kit", "Valencia", "excel-avanzado", 5, 20, 8),
    ("Kit de formación liderazgo", "KIT-LID-MIA", "training_kit", "Miami", "liderazgo-equipos", 4, 10, 7),
    ("Voucher certificación PMP", "CERT-PMP-MIA", "certification", "Miami", "gestion-proyectos", 3, 6, 4),
    ("Voucher certificación ITIL", "CERT-ITIL-VLC", "certification", "Valencia", "soporte-itil", 3, 8, 2),
    ("Portátil de onboarding", "ONB-LAP-VLC", "onboarding_equipment", "Valencia", "onboarding-soporte", 2, 6, 5),
    ("Auriculares con micrófono", "ONB-HEAD-MIA", "onboarding_equipment", "Miami", "onboarding-soporte", 10, 30, 12),
]


def main() -> None:
    host = (database_url_from_environment().host or "").lower()
    if host not in LOCAL_HOSTS:
        raise SystemExit("Refusing to seed: DATABASE_URL must point to a local PostgreSQL (never Supabase).")
    engine = get_engine()
    SQLModel.metadata.create_all(engine, tables=[Asset.__table__, AssetEntry.__table__, AssetExit.__table__])
    created = 0
    with Session(engine) as db:
        existing = set(db.scalars(select(Asset.sku)).all())
        for name, sku, category, office, programme, min_stock, inbound, outbound in PRODUCTS:
            if sku in existing:
                continue
            asset = Asset(name=name, sku=sku, category=category, office=office, programme_id=programme, min_stock=min_stock)
            db.add(asset)
            db.flush()
            db.add(AssetEntry(asset_id=asset.id, quantity=inbound, supplier="Proveedor demo", supplier_id=1,
                              unit_cost_minor=2500, office=office, user_uuid=DEMO_USER))
            db.add(AssetExit(asset_id=asset.id, quantity=outbound, exit_type="consumption", assigned_to=None,
                             recipient_type="support_agent", office=office, user_uuid=DEMO_USER))
            created += 1
        db.commit()
    print(f"demo inventory ready: {created} products created, {len(PRODUCTS) - created} already present")


if __name__ == "__main__":
    main()
