-- 0004 — Close the inventory tables to Supabase's public roles (PostgreSQL / Supabase).
--
-- Apply in one transaction (idempotent):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -1 -f infra/migrations/0004_inventory_rls.sql
--
-- Why: Supabase publishes the public schema through PostgREST. On 2026-12-13 the roles anon and
-- authenticated held SELECT, INSERT, UPDATE, DELETE and TRUNCATE on the three inventory tables, with RLS
-- disabled: anyone with the project's anon key could read or rewrite the inventory.
-- What: RLS on with no policies (no row is visible to non-owner roles) AND every privilege revoked from
-- anon/authenticated on the tables and their id sequences (RLS alone does not cover TRUNCATE).
-- Unaffected: the API connects as the table owner (postgres, BYPASSRLS), and stock is still computed only
-- through the API. Same model as telemetry_events (0003).

ALTER TABLE public.inventory_assets        ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.inventory_asset_entries ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.inventory_asset_exits   ENABLE ROW LEVEL SECURITY;

DO $$
DECLARE
    role_name text;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON public.inventory_assets, public.inventory_asset_entries, public.inventory_asset_exits FROM %I', role_name);
            EXECUTE format('REVOKE ALL ON SEQUENCE public.inventory_assets_id_seq, public.inventory_asset_entries_id_seq, public.inventory_asset_exits_id_seq FROM %I', role_name);
        END IF;
    END LOOP;
END;
$$;
