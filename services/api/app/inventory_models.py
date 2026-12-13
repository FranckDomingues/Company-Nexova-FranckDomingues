"""SQLModel persistence declarations for Nexova's asset inventory."""

from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Column, DateTime, Integer, String, text
from sqlmodel import Field, Relationship, SQLModel


class Asset(SQLModel, table=True):
    __tablename__ = "inventory_assets"
    __table_args__ = (
        CheckConstraint(
            "category IN ('training_kit', 'certification', 'onboarding_equipment')",
            name="ck_inventory_assets_category",
        ),
        CheckConstraint("office IN ('Valencia', 'Miami')", name="ck_inventory_assets_office"),
        CheckConstraint("min_stock >= 0", name="ck_inventory_assets_min_stock"),
    )

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(sa_type=String(200), nullable=False)
    sku: str = Field(sa_type=String(80), nullable=False, unique=True, index=True)
    category: str = Field(sa_type=String(40), nullable=False)
    office: str = Field(sa_type=String(40), nullable=False)
    # Nullable only for rows created before migration 0002; the API requires it for new products.
    programme_id: str | None = Field(default=None, sa_type=String(64), index=True)
    min_stock: int = Field(default=5, sa_column=Column(Integer, nullable=False, server_default=text("5")))
    entries: list["AssetEntry"] = Relationship(back_populates="asset")
    exits: list["AssetExit"] = Relationship(back_populates="asset")


class AssetEntry(SQLModel, table=True):
    __tablename__ = "inventory_asset_entries"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_inventory_asset_entries_quantity_positive"),
        CheckConstraint("office IN ('Valencia', 'Miami')", name="ck_inventory_asset_entries_office"),
        CheckConstraint("unit_cost_minor IS NULL OR unit_cost_minor >= 0", name="ck_inventory_asset_entries_unit_cost"),
    )

    id: int | None = Field(default=None, primary_key=True)
    asset_id: int = Field(foreign_key="inventory_assets.id", index=True)
    quantity: int = Field(sa_type=Integer, nullable=False)
    supplier: str = Field(sa_type=String(200), nullable=False)
    # Nullable only for rows created before migration 0002; the API requires both for new orders.
    supplier_id: int | None = Field(default=None, index=True)
    unit_cost_minor: int | None = Field(default=None)
    office: str = Field(sa_type=String(40), nullable=False)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    )
    user_uuid: str = Field(sa_type=String(36), nullable=False, index=True)
    asset: Asset = Relationship(back_populates="entries")


class AssetExit(SQLModel, table=True):
    __tablename__ = "inventory_asset_exits"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_inventory_asset_exits_quantity_positive"),
        CheckConstraint("office IN ('Valencia', 'Miami')", name="ck_inventory_asset_exits_office"),
        CheckConstraint("exit_type IN ('allocation', 'consumption')", name="ck_inventory_asset_exits_type"),
        CheckConstraint(
            "(exit_type = 'allocation' AND assigned_to IS NOT NULL AND length(trim(assigned_to)) > 0) "
            "OR (exit_type = 'consumption' AND assigned_to IS NULL)",
            name="ck_inventory_asset_exits_assignment",
        ),
        CheckConstraint(
            "recipient_type IS NULL OR recipient_type IN ('client', 'candidate', 'consultant', 'support_agent')",
            name="ck_inventory_asset_exits_recipient_type",
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    asset_id: int = Field(foreign_key="inventory_assets.id", index=True)
    quantity: int = Field(sa_type=Integer, nullable=False)
    exit_type: str = Field(sa_type=String(20), nullable=False)
    assigned_to: str | None = Field(default=None, sa_type=String(200))
    recipient_type: str | None = Field(default=None, sa_type=String(20))
    office: str = Field(sa_type=String(40), nullable=False)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    )
    user_uuid: str = Field(sa_type=String(36), nullable=False, index=True)
    asset: Asset = Relationship(back_populates="exits")
