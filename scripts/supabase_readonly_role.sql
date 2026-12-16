-- Run ONCE (or re-run safely; idempotent) in Supabase SQL Editor as the project database owner (postgres).
-- Replace the password placeholder with a strong, unique password first.
-- This creates/updates a dedicated login that can SELECT from only this asset table.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'asset_mcp_reader') THEN
        CREATE ROLE asset_mcp_reader
        WITH LOGIN
        PASSWORD 'REPLACE_WITH_A_LONG_RANDOM_PASSWORD'
        NOSUPERUSER
        NOCREATEDB
        NOCREATEROLE
        NOINHERIT
        NOREPLICATION;
    ELSE
        ALTER ROLE asset_mcp_reader
        WITH LOGIN
        PASSWORD 'REPLACE_WITH_A_LONG_RANDOM_PASSWORD'
        NOSUPERUSER
        NOCREATEDB
        NOCREATEROLE
        NOINHERIT
        NOREPLICATION;
    END IF;
END
$$;

GRANT CONNECT ON DATABASE postgres TO asset_mcp_reader;
GRANT USAGE ON SCHEMA public TO asset_mcp_reader;
REVOKE CREATE ON SCHEMA public FROM asset_mcp_reader;

REVOKE ALL PRIVILEGES ON TABLE public.asset_accounting_records FROM asset_mcp_reader;
GRANT SELECT ON TABLE public.asset_accounting_records TO asset_mcp_reader;

-- The table already has RLS enabled. Without this role-specific SELECT policy,
-- the reader role could connect and have SELECT permission but see zero rows.
DROP POLICY IF EXISTS asset_mcp_reader_select
ON public.asset_accounting_records;

CREATE POLICY asset_mcp_reader_select
ON public.asset_accounting_records
FOR SELECT
TO asset_mcp_reader
USING (true);

-- Extra guards for sessions started by this role. Table grants remain the
-- primary enforcement: the role has no INSERT/UPDATE/DELETE/TRUNCATE grants.
ALTER ROLE asset_mcp_reader SET default_transaction_read_only = on;
ALTER ROLE asset_mcp_reader SET statement_timeout = '10000';

-- Verify effective table privileges. Expected: SELECT=true; all write privileges=false.
SELECT
    has_table_privilege('asset_mcp_reader', 'public.asset_accounting_records', 'SELECT') AS can_select,
    has_table_privilege('asset_mcp_reader', 'public.asset_accounting_records', 'INSERT') AS can_insert,
    has_table_privilege('asset_mcp_reader', 'public.asset_accounting_records', 'UPDATE') AS can_update,
    has_table_privilege('asset_mcp_reader', 'public.asset_accounting_records', 'DELETE') AS can_delete,
    has_table_privilege('asset_mcp_reader', 'public.asset_accounting_records', 'TRUNCATE') AS can_truncate;

-- Optional: test row visibility as the new role. Expected count: 996.
SET ROLE asset_mcp_reader;
SELECT COUNT(*) AS visible_asset_rows
FROM public.asset_accounting_records;
RESET ROLE;
