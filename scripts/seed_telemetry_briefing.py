#!/usr/bin/env python3
"""Reproducible seed for the telemetry BRIEFING (section 5), run through the real API routes.

Creates, in a LOCAL PostgreSQL only:
  - 3 material suppliers in the supplier directory (TinyDB store given by SUPPLIER_DB_PATH),
  - 7 products covering training_kit, certification and onboarding_equipment, in 3 programmes,
  - 14 inbound and 14 outbound orders across Valencia (EUR) and Miami (USD),
  - which the API itself flags as 2 stock_threshold_triggered crossings and 1 kit_cost_variance_detected.

The data is synthetic course data for the fictional company Nexova (no real people: allocations use agent codes).
Every request goes through FastAPI (TestClient), so threshold and cost-variance detection are the production code.

    docker run -d --name nexova-pg-telemetry -e POSTGRES_PASSWORD=localdev -e POSTGRES_DB=nexova_local \
      -p 127.0.0.1:55432:5432 postgres:16 -c ssl=on \
      -c ssl_cert_file=/etc/ssl/certs/ssl-cert-snakeoil.pem -c ssl_key_file=/etc/ssl/private/ssl-cert-snakeoil.key
    DATABASE_URL=postgresql+psycopg://postgres:localdev@127.0.0.1:55432/nexova_local \
    SUPPLIER_DB_PATH=/tmp/nexova-telemetry/suppliers.json JWT_SECRET_KEY=<32+ chars> \
      uv run --project services/api python scripts/seed_telemetry_briefing.py [--reset]

It refuses any database host other than localhost/127.0.0.1 (never Supabase) and refuses to run twice
unless --reset, which deletes only rows of products whose SKU starts with BRF-.

--with-events also sends, through the real POST /telemetry/events, the events the backoffice would emit for
those orders (inbound_order_created, outbound_order_created, stock_threshold_triggered and
kit_cost_variance_detected, built like uis/backoffice/inventory/src/views/inbound.ts and outbound.ts), plus
one client retry of the first outbound event (same eventId) so the business pipeline's deduplication
(data/pipelines/pipeline.py) has a real duplicate to remove. --reset never deletes telemetry_events (append-only).
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402
from sqlmodel import Session  # noqa: E402

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
SKU_PREFIX = "BRF-"

SUPPLIERS = [
    # key, directory record
    ("turia", {"name": "Imprenta Turia (seed)", "country": "Spain", "categories": ["office_and_facilities"],
               "monthly_rate": 1.0, "currency": "EUR", "status": "active", "notes": "Seed BRIEFING telemetría."}),
    ("miami_print", {"name": "Miami Print Co (seed)", "country": "USA", "categories": ["office_and_facilities"],
                     "monthly_rate": 1.0, "currency": "USD", "status": "active", "notes": "Seed BRIEFING telemetría."}),
    ("bayside", {"name": "Bayside Hardware (seed)", "country": "USA", "categories": ["it_and_software_licenses"],
                 "monthly_rate": 1.0, "currency": "USD", "status": "active", "notes": "Seed BRIEFING telemetría."}),
]

PRODUCTS = [
    # key, name, sku, category, office, programme_id, min_stock
    ("vlc_cert", "Kit de certificación en ventas B2B", "BRF-VLC-CERT-VB2B", "certification", "Valencia", "ventas-b2b", 5),
    ("mia_cert", "Kit de certificación en ventas B2B", "BRF-MIA-CERT-VB2B", "certification", "Miami", "ventas-b2b", 5),
    ("vlc_lid", "Kit de formación en liderazgo básico", "BRF-VLC-KIT-LID", "training_kit", "Valencia", "liderazgo-basico", 4),
    ("mia_lid", "Kit de formación en liderazgo básico", "BRF-MIA-KIT-LID", "training_kit", "Miami", "liderazgo-basico", 4),
    ("vlc_man", "Manual de onboarding — soporte", "BRF-VLC-MAN-SOP", "training_kit", "Valencia", "onboarding-soporte", 6),
    ("mia_cred", "Credencial de acceso", "BRF-MIA-CRED", "onboarding_equipment", "Miami", "onboarding-soporte", 10),
    ("mia_lap", "Laptop de asignación temporal", "BRF-MIA-LAP", "onboarding_equipment", "Miami", "onboarding-soporte", 3),
]

# ("in", product, quantity, supplier, unit_cost_minor) | ("out", product, quantity, exit_type, recipient_type, agent_code)
ORDERS = [
    ("in", "vlc_cert", 20, "turia", 1250),
    ("in", "mia_cert", 15, "miami_print", 1400),
    ("in", "vlc_lid", 12, "turia", 2200),
    ("in", "mia_lid", 10, "miami_print", 2600),
    ("in", "vlc_man", 30, "turia", 450),
    ("in", "mia_cred", 25, "miami_print", 300),
    ("in", "mia_lap", 6, "bayside", 65000),
    ("in", "vlc_cert", 10, "turia", 1250),
    ("out", "vlc_cert", 8, "consumption", "client", None),
    ("out", "mia_cert", 5, "consumption", "candidate", None),
    ("out", "vlc_lid", 4, "consumption", "consultant", None),
    ("out", "mia_cred", 9, "allocation", "support_agent", "AG-MIA-001..009"),
    ("in", "vlc_cert", 10, "turia", 1250),
    ("out", "vlc_man", 10, "consumption", "support_agent", None),
    ("out", "mia_lap", 2, "allocation", "support_agent", "AG-MIA-010..011"),
    ("out", "vlc_cert", 12, "consumption", "candidate", None),
    ("in", "mia_lid", 5, "miami_print", 2600),
    ("in", "vlc_cert", 5, "turia", 1450),            # +16 % vs median 1250 → kit_cost_variance_detected
    ("out", "vlc_cert", 19, "consumption", "client", None),
    ("out", "vlc_cert", 2, "consumption", "consultant", None),   # 6 → 4, min 5 → stock_threshold_triggered
    ("out", "mia_cred", 7, "allocation", "support_agent", "AG-MIA-012..018"),  # 16 → 9, min 10 → triggered
    ("out", "mia_lid", 6, "consumption", "client", None),
    ("out", "vlc_lid", 3, "consumption", "candidate", None),
    ("out", "mia_cert", 3, "consumption", "candidate", None),
    ("out", "vlc_man", 8, "consumption", "support_agent", None),
    ("in", "mia_cert", 8, "miami_print", 1420),
    ("in", "mia_lap", 2, "bayside", 66000),
    ("in", "vlc_lid", 6, "turia", 2250),
]


def backoffice_event(event_type: str, product: dict, quantity: int, extra: dict, user_uuid: str, session_id: str) -> dict:
    """The envelope + inventoryCore() properties the backoffice sends (services/telemetry.ts, instrumentation.ts)."""
    office = product["office"].lower()
    return {
        "eventId": str(uuid.uuid4()),
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{datetime.now(timezone.utc).microsecond // 1000:03d}Z",
        "sessionId": session_id, "userId": user_uuid, "event_type": event_type, "schemaVersion": "1.0.0",
        "requestId": str(uuid.uuid4()), "source": "backoffice_web", "environment": "development", "appVersion": "seed",
        "properties": {"office": office, "product_id": product["id"], "product_category": product["category"],
                       "programme_id": product["programme_id"], "quantity": quantity,
                       "currency": {"valencia": "EUR", "miami": "USD"}[office], **extra},
    }


def assert_local_database() -> None:
    from app.sql_database import database_url_from_environment

    host = (database_url_from_environment().host or "").lower()
    if host not in LOCAL_HOSTS:
        raise SystemExit(f"Refusing to seed: DATABASE_URL host must be local ({', '.join(sorted(LOCAL_HOSTS))}).")
    if not os.environ.get("SUPPLIER_DB_PATH", "").strip():
        raise SystemExit("Set SUPPLIER_DB_PATH explicitly to the local TinyDB store to use.")


def reset_seed_rows() -> int:
    from app.inventory_models import Asset, AssetEntry, AssetExit
    from app.sql_database import get_engine

    with Session(get_engine()) as db:
        ids = list(db.scalars(select(Asset.id).where(Asset.sku.startswith(SKU_PREFIX))).all())
        if ids:
            db.exec(delete(AssetExit).where(AssetExit.asset_id.in_(ids)))
            db.exec(delete(AssetEntry).where(AssetEntry.asset_id.in_(ids)))
            db.exec(delete(Asset).where(Asset.id.in_(ids)))
            db.commit()
        return len(ids)


def ensure_suppliers() -> dict[str, int]:
    from app.database import get_suppliers_table
    from app.models import SupplierCreate

    table = get_suppliers_table()
    ids = {}
    for key, record in SUPPLIERS:
        existing = next((row for row in table.all() if row.get("name") == record["name"]), None)
        if existing is None:
            document = SupplierCreate.model_validate(record).model_dump(mode="json")
            document["updated_at"] = datetime.now(timezone.utc).isoformat()
            doc_id = table.insert(document)
            table.update({"id": doc_id}, doc_ids=[doc_id])
            ids[key] = doc_id
        else:
            ids[key] = existing["id"]
    return ids


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reset", action="store_true", help="delete previous BRF- seed rows first")
    parser.add_argument("--with-events", action="store_true",
                        help="also send the backoffice telemetry events of every order to POST /telemetry/events")
    args = parser.parse_args()
    assert_local_database()

    from app.inventory_models import Asset
    from app.main import app
    from app.sql_database import get_engine

    with TestClient(app) as client:  # startup runs create_all on the local database
        if args.reset:
            print(f"reset: removed {reset_seed_rows()} seed products and their orders")
        with Session(get_engine()) as db:
            if db.scalars(select(Asset.id).where(Asset.sku.startswith(SKU_PREFIX))).first() is not None:
                raise SystemExit("Seed rows already exist; re-run with --reset.")
        supplier_ids = ensure_suppliers()
        email, password = f"seed-telemetry-{secrets.token_hex(4)}@example.com", secrets.token_urlsafe(18)
        assert client.post("/users", json={"email": email, "password": password}).status_code == 201
        token = client.post("/auth/login", data={"username": email, "password": password}).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        user_uuid = client.get("/auth/me", headers=headers).json()["user_uuid"]
        session_id = str(uuid.uuid4())
        events: list[dict] = []

        def emit(event_type: str, product: dict, quantity: int, extra: dict) -> None:
            if args.with_events:
                events.append(backoffice_event(event_type, product, quantity, extra, user_uuid, session_id))

        products = {}
        for key, name, sku, category, office, programme, min_stock in PRODUCTS:
            response = client.post("/inventory/products", headers=headers, json={
                "name": name, "sku": sku, "category": category, "office": office,
                "programme_id": programme, "min_stock": min_stock})
            assert response.status_code == 201, response.text
            products[key] = response.json()

        log, thresholds, variances = [], [], []
        for order in ORDERS:
            product = products[order[1]]
            if order[0] == "in":
                _, key, quantity, supplier, cost = order
                response = client.post("/inventory/orders/inbound", headers=headers, json={
                    "asset_id": product["id"], "quantity": quantity, "supplier_id": supplier_ids[supplier],
                    "unit_cost_minor": cost, "office": product["office"]})
                assert response.status_code == 201, response.text
                body = response.json()
                line = f"IN  {product['sku']:<18} +{quantity:<3} {cost:>6} {body['currency']} stock→{body['stock_after']}"
                emit("inbound_order_created", product, quantity, {
                    "order_id": body["id"], "supplier_id": body["supplier_id"], "unit_cost_minor": body["unit_cost_minor"],
                    "total_cost_minor": body["unit_cost_minor"] * quantity, "stock_after": body["stock_after"]})
                if body["cost_variance"]:
                    variance = body["cost_variance"]
                    emit("kit_cost_variance_detected", product, quantity, {
                        "order_id": body["id"], "supplier_id": body["supplier_id"], "unit_cost_minor": body["unit_cost_minor"],
                        **{k: variance[k] for k in ("baseline_unit_cost_minor", "baseline_sample_size", "variance_pct",
                                                    "threshold_pct", "direction")}})
                    variances.append({"sku": product["sku"], "order_id": body["id"], **body["cost_variance"]})
                    line += f"  ⚠ kit_cost_variance_detected {body['cost_variance']['variance_pct']:+.1f}%"
            else:
                _, key, quantity, exit_type, recipient, agent = order
                response = client.post("/inventory/orders/outbound", headers=headers, json={
                    "asset_id": product["id"], "quantity": quantity, "exit_type": exit_type,
                    "assigned_to": agent if exit_type == "allocation" else None,
                    "recipient_type": recipient, "office": product["office"]})
                assert response.status_code == 201, response.text
                body = response.json()
                line = f"OUT {product['sku']:<18} -{quantity:<3} {recipient:<13} stock {body['stock_before']}→{body['stock_after']} (min {body['threshold']})"
                emit("outbound_order_created", product, quantity, {
                    "order_id": body["id"], "recipient_type": body["recipient_type"], "exit_type": body["exit_type"],
                    "stock_after": body["stock_after"]})
                if body["threshold_crossed"]:
                    emit("stock_threshold_triggered", product, quantity, {
                        "trigger_reason": "outbound_order", "trigger_order_id": body["id"],
                        "stock_before": body["stock_before"], "stock_after": body["stock_after"],
                        "threshold": body["threshold"], "is_depleted": body["stock_after"] == 0})
                    thresholds.append({"sku": product["sku"], "order_id": body["id"], "stock_before": body["stock_before"],
                                       "stock_after": body["stock_after"], "threshold": body["threshold"]})
                    line += "  ⚠ stock_threshold_triggered"
            log.append(line)

        telemetry = None
        if args.with_events:
            retry = next(e for e in events if e["event_type"] == "outbound_order_created")
            batch = [*events, dict(retry)]  # a client retry: same eventId sent twice
            response = client.post("/telemetry/events", json={"events": batch})
            assert response.status_code == 200, response.text
            telemetry = {"sent": len(batch), **response.json(), "duplicate_event_id": retry["eventId"],
                         "by_type": {t: sum(e["event_type"] == t for e in batch) for t in sorted({e["event_type"] for e in batch})}}

    print("\n".join(log))
    inbound = [o for o in ORDERS if o[0] == "in"]
    outbound = [o for o in ORDERS if o[0] == "out"]
    office = {key: office for key, _, _, _, office, _, _ in PRODUCTS}
    summary = {
        "products": len(PRODUCTS),
        "categories": sorted({p[3] for p in PRODUCTS}),
        "programmes": sorted({p[5] for p in PRODUCTS}),
        "inbound_orders": {"total": len(inbound), "Valencia": sum(office[o[1]] == "Valencia" for o in inbound),
                           "Miami": sum(office[o[1]] == "Miami" for o in inbound)},
        "outbound_orders": {"total": len(outbound), "Valencia": sum(office[o[1]] == "Valencia" for o in outbound),
                            "Miami": sum(office[o[1]] == "Miami" for o in outbound)},
        "stock_threshold_triggered": thresholds,
        "kit_cost_variance_detected": variances,
    }
    if telemetry is not None:
        summary["telemetry_events"] = telemetry
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if telemetry is not None and telemetry["stored"] != telemetry["sent"]:
        print("TELEMETRY EVENTS REJECTED")
        return 1
    ok = (6 <= summary["products"] <= 8 and len(summary["categories"]) == 3 and len(summary["programmes"]) >= 3
          and 12 <= len(inbound) <= 15 and 12 <= len(outbound) <= 15 and len(thresholds) >= 2 and len(variances) >= 1)
    print("BRIEFING §5 SEED OK" if ok else "BRIEFING §5 SEED INCOMPLETE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
