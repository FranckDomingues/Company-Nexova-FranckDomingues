-- 0002 — Inventory fields required by the telemetry BRIEFING (PostgreSQL).
--
-- Fresh databases get this schema from SQLModel.metadata.create_all at API startup. This script
-- upgrades a database created before it. Apply in one transaction:
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -1 -f infra/migrations/0002_inventory_telemetry_fields.sql
-- It is idempotent (IF NOT EXISTS / DROP ... IF EXISTS) and has NOT been applied to Supabase:
-- that requires explicit approval.
--
-- Legacy categories are mapped to the BRIEFING ones:
--   hardware, peripherals, office_supplies -> onboarding_equipment (onboarding kits: laptops, peripherals, supplies)
--   training_materials                     -> training_kit
-- Legacy rows keep programme_id, supplier_id, unit_cost_minor and recipient_type NULL: they are not
-- back-filled with invented values. The API requires them for every new product and order.

-- Products: BRIEFING categories, programme, server-side minimum stock.
ALTER TABLE inventory_assets DROP CONSTRAINT IF EXISTS ck_inventory_assets_category;
UPDATE inventory_assets SET category = 'onboarding_equipment'
    WHERE category IN ('hardware', 'peripherals', 'office_supplies');
UPDATE inventory_assets SET category = 'training_kit' WHERE category = 'training_materials';
ALTER TABLE inventory_assets ADD CONSTRAINT ck_inventory_assets_category
    CHECK (category IN ('training_kit', 'certification', 'onboarding_equipment'));
ALTER TABLE inventory_assets ADD COLUMN IF NOT EXISTS programme_id VARCHAR(64);
ALTER TABLE inventory_assets ADD COLUMN IF NOT EXISTS min_stock INTEGER NOT NULL DEFAULT 5;
ALTER TABLE inventory_assets DROP CONSTRAINT IF EXISTS ck_inventory_assets_min_stock;
ALTER TABLE inventory_assets ADD CONSTRAINT ck_inventory_assets_min_stock CHECK (min_stock >= 0);
CREATE INDEX IF NOT EXISTS ix_inventory_assets_programme_id ON inventory_assets (programme_id);

-- Inbound orders: supplier from the directory and unit cost (minor units of the office currency).
ALTER TABLE inventory_asset_entries ADD COLUMN IF NOT EXISTS supplier_id INTEGER;
ALTER TABLE inventory_asset_entries ADD COLUMN IF NOT EXISTS unit_cost_minor INTEGER;
ALTER TABLE inventory_asset_entries DROP CONSTRAINT IF EXISTS ck_inventory_asset_entries_unit_cost;
ALTER TABLE inventory_asset_entries ADD CONSTRAINT ck_inventory_asset_entries_unit_cost
    CHECK (unit_cost_minor IS NULL OR unit_cost_minor >= 0);
CREATE INDEX IF NOT EXISTS ix_inventory_asset_entries_supplier_id ON inventory_asset_entries (supplier_id);

-- Outbound orders: recipient type instead of any personal detail in telemetry.
ALTER TABLE inventory_asset_exits ADD COLUMN IF NOT EXISTS recipient_type VARCHAR(20);
ALTER TABLE inventory_asset_exits DROP CONSTRAINT IF EXISTS ck_inventory_asset_exits_recipient_type;
ALTER TABLE inventory_asset_exits ADD CONSTRAINT ck_inventory_asset_exits_recipient_type
    CHECK (recipient_type IS NULL OR recipient_type IN ('client', 'candidate', 'consultant', 'support_agent'));
