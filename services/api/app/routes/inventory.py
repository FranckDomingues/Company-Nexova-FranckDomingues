"""Nexova inventory API; TinyDB remains the sole authentication source."""

import json
import os
from statistics import median
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session
from tinydb.table import Table

from app.auth import CurrentUser
from app.database import get_suppliers_table
from app.inventory_models import Asset, AssetEntry, AssetExit
from app.inventory_schemas import (
    OFFICE_CURRENCY, AssetCreate, AssetEntryCreate, AssetEntryResponse, AssetExitCreate,
    AssetExitResponse, AssetResponse, CostVariance, DirectStockEditRejected, DirectStockEditTarget,
    InventoryOrderResponse, SupplierOption,
)
from app.sql_database import get_db

router = APIRouter(prefix="/inventory", tags=["Inventory"])
DbSession = Annotated[Session, Depends(get_db)]
SupplierTable = Annotated[Table, Depends(get_suppliers_table)]

# kit_cost_variance_detected (telemetry plan): median of the last 5 inbound orders of the same
# product + supplier (+ office, hence currency) within the last orders; needs at least 3 of them.
COST_BASELINE_WINDOW = 5
COST_BASELINE_MIN_SAMPLE = 3
STOCK_FIELDS = ("current_stock", "stock", "quantity")
DIRECT_EDIT_MESSAGE = ("El stock no se modifica directamente: registra una orden de entrada o de salida "
                       "para que el cambio quede trazado.")


def cost_variance_threshold_pct() -> float:
    try:
        value = float(os.environ.get("INVENTORY_COST_VARIANCE_THRESHOLD_PCT", "10"))
    except ValueError:
        value = 10.0
    return value if value > 0 else 10.0


def detect_cost_variance(history: list[int], unit_cost: int, threshold_pct: float) -> CostVariance | None:
    """Compare a unit cost with the median of up to the last 5 previous costs (newest first)."""
    sample = history[:COST_BASELINE_WINDOW]
    if len(sample) < COST_BASELINE_MIN_SAMPLE:
        return None
    baseline = int(round(median(sample)))
    if baseline <= 0:
        return None
    variance = round((unit_cost - baseline) / baseline * 100, 1)
    if abs(variance) <= threshold_pct:
        return None
    return CostVariance(baseline_unit_cost_minor=baseline, baseline_sample_size=len(sample), variance_pct=variance,
                        threshold_pct=threshold_pct, direction="increase" if variance > 0 else "decrease")


def threshold_crossed(stock_before: int, stock_after: int, threshold: int) -> bool:
    """stock_threshold_triggered fires once per downward crossing of the minimum, not on every order below it."""
    return stock_before > threshold >= stock_after


def _stock(db: Session, asset_id: int) -> int:
    inbound = db.scalar(select(func.coalesce(func.sum(AssetEntry.quantity), 0)).where(AssetEntry.asset_id == asset_id)) or 0
    outbound = db.scalar(select(func.coalesce(func.sum(AssetExit.quantity), 0)).where(AssetExit.asset_id == asset_id)) or 0
    return int(inbound) - int(outbound)


def _asset_out(asset: Asset, stock: int) -> AssetResponse:
    return AssetResponse(id=asset.id, name=asset.name, sku=asset.sku, category=asset.category, office=asset.office,
                         programme_id=asset.programme_id, min_stock=asset.min_stock,
                         currency=OFFICE_CURRENCY[asset.office], current_stock=stock)


def _asset_response(db: Session, asset: Asset) -> AssetResponse:
    return _asset_out(asset, _stock(db, asset.id))


def _user_uuid(user: dict) -> str:
    value = user.get("user_uuid")
    if not value:
        raise HTTPException(status_code=401, detail="Authenticated TinyDB user has no UUID")
    return str(value)


@router.get("/products", response_model=list[AssetResponse])
def list_assets(db: DbSession):
    assets = db.scalars(select(Asset).order_by(Asset.id)).all()
    if not assets:
        return []
    inbound = {row[0]: row[1] for row in db.exec(select(AssetEntry.asset_id, func.sum(AssetEntry.quantity)).group_by(AssetEntry.asset_id)).all()}
    outbound = {row[0]: row[1] for row in db.exec(select(AssetExit.asset_id, func.sum(AssetExit.quantity)).group_by(AssetExit.asset_id)).all()}
    return [_asset_out(a, int(inbound.get(a.id) or 0) - int(outbound.get(a.id) or 0)) for a in assets]


@router.post("/products", response_model=AssetResponse, status_code=status.HTTP_201_CREATED)
def create_asset(payload: AssetCreate, db: DbSession, user: CurrentUser):
    _user_uuid(user)
    asset = Asset(**payload.model_dump())
    db.add(asset)
    try:
        db.commit()
        db.refresh(asset)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="SKU already exists") from None
    return _asset_response(db, asset)


@router.get("/products/{asset_id}", response_model=AssetResponse)
def get_asset(asset_id: int, db: DbSession):
    asset = db.get(Asset, asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    return _asset_response(db, asset)


@router.api_route("/products/{asset_id}", methods=["PUT", "PATCH"], status_code=status.HTTP_405_METHOD_NOT_ALLOWED,
                  response_model=DirectStockEditRejected, responses={405: {"model": DirectStockEditRejected}})
async def reject_direct_stock_edit(asset_id: int, request: Request, db: DbSession, user: CurrentUser):
    """Stock only changes through inbound/outbound orders. Any direct edit is rejected with enough context
    for the backoffice to emit direct_stock_edit_rejected (never the user's identity or free text)."""
    _user_uuid(user)
    try:
        body = json.loads(await request.body() or b"{}")
    except ValueError:
        body = None
    keys = list(body) if isinstance(body, dict) else []
    attempted = [field for field in STOCK_FIELDS if field in keys] or ["other"]
    value = next((body[field] for field in STOCK_FIELDS if isinstance(body, dict) and field in body), None)
    asset = db.get(Asset, asset_id)
    product = None if asset is None else DirectStockEditTarget(
        id=asset.id, office=asset.office, category=asset.category, programme_id=asset.programme_id,
        currency=OFFICE_CURRENCY[asset.office])
    content = DirectStockEditRejected(
        detail=DIRECT_EDIT_MESSAGE, code="direct_stock_edit_rejected", product=product, attempted_fields=attempted,
        attempted_value=value if isinstance(value, int) and not isinstance(value, bool) else None)
    return JSONResponse(status_code=405, content=content.model_dump(), headers={"Allow": "GET"})


@router.get("/suppliers", response_model=list[SupplierOption])
def list_supplier_options(table: SupplierTable, user: CurrentUser):
    """Active suppliers for the inbound form; only id, name and currency (no contacts or notes)."""
    return [SupplierOption(id=record["id"], name=record["name"], currency=record["currency"])
            for record in table.all() if record.get("status") == "active" and record.get("id")]


@router.post("/orders/inbound", response_model=AssetEntryResponse, status_code=status.HTTP_201_CREATED)
def create_entry(payload: AssetEntryCreate, db: DbSession, user: CurrentUser, suppliers: SupplierTable):
    user_uuid = _user_uuid(user)
    asset = db.get(Asset, payload.asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    if payload.office != asset.office:
        raise HTTPException(status_code=422, detail="Order office must match asset office")
    supplier = suppliers.get(doc_id=payload.supplier_id)
    if supplier is None or supplier.get("status") != "active":
        raise HTTPException(status_code=422, detail="Supplier not found or not active")
    history = db.scalars(
        select(AssetEntry.unit_cost_minor)
        .where(AssetEntry.asset_id == asset.id, AssetEntry.supplier_id == payload.supplier_id,
               AssetEntry.office == asset.office, AssetEntry.unit_cost_minor.is_not(None))
        .order_by(AssetEntry.created_at.desc(), AssetEntry.id.desc())
        .limit(COST_BASELINE_WINDOW)
    ).all()
    variance = detect_cost_variance([int(cost) for cost in history], payload.unit_cost_minor, cost_variance_threshold_pct())
    entry = AssetEntry(**payload.model_dump(), supplier=supplier["name"], user_uuid=user_uuid)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return AssetEntryResponse(
        id=entry.id, asset_id=entry.asset_id, quantity=entry.quantity, supplier=entry.supplier,
        supplier_id=entry.supplier_id, unit_cost_minor=entry.unit_cost_minor, currency=OFFICE_CURRENCY[entry.office],
        office=entry.office, created_at=entry.created_at, user_uuid=entry.user_uuid,
        stock_after=_stock(db, asset.id), cost_variance=variance)


@router.post("/orders/outbound", response_model=AssetExitResponse, status_code=status.HTTP_201_CREATED)
def create_exit(payload: AssetExitCreate, db: DbSession, user: CurrentUser):
    user_uuid = _user_uuid(user)
    try:
        # Lock the parent asset row to serialize all exits for this asset in PostgreSQL.
        # The lock persists until commit/rollback; no write occurs before stock validation.
        stmt = select(Asset).where(Asset.id == payload.asset_id).with_for_update()
        asset = db.exec(stmt).first()
        if asset is not None and not isinstance(asset, Asset):
            asset = asset[0]
        if asset is None:
            raise HTTPException(status_code=404, detail="Asset not found")
        if payload.office != asset.office:
            raise HTTPException(status_code=422, detail="Order office must match asset office")
        available = _stock(db, asset.id)
        if payload.quantity > available:
            raise HTTPException(status_code=400, detail=f"Insufficient stock for asset '{asset.name}'. Available: {available}, requested: {payload.quantity}.")
        record = AssetExit(**payload.model_dump(), user_uuid=user_uuid)
        db.add(record)
        db.commit()
        db.refresh(record)
        stock_after = available - record.quantity
        return AssetExitResponse(
            id=record.id, asset_id=record.asset_id, quantity=record.quantity, exit_type=record.exit_type,
            assigned_to=record.assigned_to, recipient_type=record.recipient_type,
            currency=OFFICE_CURRENCY[record.office], office=record.office, created_at=record.created_at,
            user_uuid=record.user_uuid, stock_before=available, stock_after=stock_after, threshold=asset.min_stock,
            threshold_crossed=threshold_crossed(available, stock_after, asset.min_stock))
    except Exception:
        db.rollback()
        raise


@router.get("/orders", response_model=list[InventoryOrderResponse])
def list_orders(db: DbSession):
    # Two joined queries avoid per-order asset lookups (N+1).
    entries = db.exec(select(AssetEntry, Asset.name, Asset.sku).join(Asset, Asset.id == AssetEntry.asset_id)).all()
    exits = db.exec(select(AssetExit, Asset.name, Asset.sku).join(Asset, Asset.id == AssetExit.asset_id)).all()
    result = [InventoryOrderResponse(kind="inbound", id=o.id, asset_id=o.asset_id, asset_name=name,
             asset_sku=sku, quantity=o.quantity, office=o.office, created_at=o.created_at,
             user_uuid=o.user_uuid, supplier=o.supplier) for o, name, sku in entries]
    result.extend(InventoryOrderResponse(kind="outbound", id=o.id, asset_id=o.asset_id, asset_name=name,
             asset_sku=sku, quantity=o.quantity, office=o.office, created_at=o.created_at,
             user_uuid=o.user_uuid, exit_type=o.exit_type, assigned_to=o.assigned_to) for o, name, sku in exits)
    return sorted(result, key=lambda item: (item.created_at, item.kind, item.id))
