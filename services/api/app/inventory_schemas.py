"""Independent API contracts for inventory resources."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

# Telemetry BRIEFING (Nexova): material categories, programme slugs, office currencies.
Category = Literal["training_kit", "certification", "onboarding_equipment"]
Office = Literal["Valencia", "Miami"]
ExitType = Literal["allocation", "consumption"]
RecipientType = Literal["client", "candidate", "consultant", "support_agent"]
Currency = Literal["EUR", "USD"]
ProgrammeId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=64)]
OFFICE_CURRENCY: dict[str, Currency] = {"Valencia": "EUR", "Miami": "USD"}
DEFAULT_MIN_STOCK = 5


class AssetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    sku: str = Field(min_length=1, max_length=80)
    category: Category
    office: Office
    programme_id: ProgrammeId
    min_stock: int = Field(default=DEFAULT_MIN_STOCK, ge=0, le=100_000)


class AssetResponse(BaseModel):
    """Product row/detail; the list view renders every field, so list and detail share it.
    Output only: no input constraints, and current_stock is computed, never accepted."""
    id: int
    name: str
    sku: str
    category: Category
    office: Office
    programme_id: str | None
    min_stock: int
    currency: Currency
    current_stock: int


class AssetEntryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: int = Field(gt=0)
    quantity: int = Field(gt=0)
    supplier_id: int = Field(gt=0)
    unit_cost_minor: int = Field(ge=0, le=100_000_000)
    office: Office


class AssetExitCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: int = Field(gt=0)
    quantity: int = Field(gt=0)
    exit_type: ExitType
    assigned_to: str | None = Field(default=None, max_length=200)
    recipient_type: RecipientType
    office: Office

    @model_validator(mode="after")
    def assignment_matches_type(self):
        if self.exit_type == "allocation" and not (self.assigned_to and self.assigned_to.strip()):
            raise ValueError("assigned_to is required for allocation")
        if self.exit_type == "consumption" and self.assigned_to is not None:
            raise ValueError("assigned_to must be null for consumption")
        return self


class CostVariance(BaseModel):
    """Unit cost of this inbound order vs. the median of the same product + supplier + currency."""
    baseline_unit_cost_minor: int
    baseline_sample_size: int
    variance_pct: float
    threshold_pct: float
    direction: Literal["increase", "decrease"]


class AssetEntryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    asset_id: int
    quantity: int
    supplier: str
    supplier_id: int
    unit_cost_minor: int
    currency: Currency
    office: Office
    created_at: datetime
    user_uuid: str
    stock_after: int
    cost_variance: CostVariance | None


class AssetExitResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    asset_id: int
    quantity: int
    exit_type: ExitType
    assigned_to: str | None
    recipient_type: RecipientType
    currency: Currency
    office: Office
    created_at: datetime
    user_uuid: str
    stock_before: int
    stock_after: int
    threshold: int
    threshold_crossed: bool


class InventoryOrderResponse(BaseModel):
    kind: Literal["inbound", "outbound"]
    id: int
    asset_id: int
    asset_name: str
    asset_sku: str
    quantity: int
    office: Office
    created_at: datetime
    user_uuid: str
    supplier: str | None = None
    exit_type: ExitType | None = None
    assigned_to: str | None = None


class SupplierOption(BaseModel):
    """Active supplier choice for the inbound form (any authenticated operator)."""
    id: int
    name: str
    currency: Currency


class DirectStockEditTarget(BaseModel):
    id: int
    office: Office
    category: Category
    programme_id: str | None
    currency: Currency


class DirectStockEditRejected(BaseModel):
    """Body of the 405 returned to any attempt to set stock outside an order."""
    detail: str
    code: Literal["direct_stock_edit_rejected"]
    product: DirectStockEditTarget | None
    attempted_fields: list[Literal["current_stock", "stock", "quantity", "other"]]
    attempted_value: int | None
