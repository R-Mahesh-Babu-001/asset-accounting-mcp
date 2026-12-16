# Asset Accounting Read-Only MCP

A production-grade, read-only FastMCP server for querying `public.asset_accounting_records` in PostgreSQL / Supabase.

## Capabilities

### Tools (all marked `read_only_hint=True`, `destructive_hint=False`, `idempotent_hint=True`)

- `get_asset_summary` — total, capitalized, and retired record counts plus total historical cost, salvage value, and net book value.
- `get_asset_status_summary` — asset counts and financial totals grouped by lifecycle status.
- `search_assets` — paginated search (`items`, `total_count`, `count`, `limit`, `offset`, `has_more`) with `ILIKE` wildcard-escaped text search and optional `status` (`Capitalized` / `Retired`) and `cost_center` filters.
- `get_asset_by_id` — fetch one row by database-generated `id` (`{"found": bool, "asset": ...}`).
- `get_asset_by_fixed_asset` — paginated exact lookup by `fixed_asset`.
- `get_asset_by_material` — paginated exact lookup by `individual_material`.
- `get_asset_by_excel_row` — fetch one row by `source_excel_row` (`{"found": bool, "asset": ...}`).
- `list_cost_centers` — paginated distinct cost centers with asset counts and financial totals, sortable by `cost_center`, `total_assets`, `historical_cost`, or `net_book_value`.
- `get_top_assets` — top assets ranked by `historical_cost`, `net_book_value`, or `salvage_value` with optional `status` and `cost_center` filters.

### Resources & Prompts

- Resource `asset-accounting://schema` — documents `public.asset_accounting_records` columns and formatting conventions.
- Prompt `asset_portfolio_review` — structured portfolio audit workflow.

All database calls are parameterised `SELECT` statements. Results are capped by `MAX_RESULTS` (default `100`). Monetary `numeric` values are returned as strings to preserve exact precision, and `date`/`datetime`/`UUID` values are ISO-formatted.

## 1. Create a Python environment

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## 2. Create the dedicated database role

1. Open Supabase Dashboard → SQL Editor → New query.
2. Run `supabase_readonly_role.sql` once as `postgres` (after replacing `REPLACE_WITH_A_LONG_RANDOM_PASSWORD`).
3. Confirm `can_select=true`, all write privileges are `false`, and `visible_asset_rows=996`.

## 3. Configure `.env`

```bash
cp .env.example .env
```

Set `DATABASE_URL` to your `asset_mcp_reader.<PROJECT_REF>` Session Pooler connection string. Never commit `.env` to Git.

## 4. Run Tests

Run the offline unit & FastMCP client test suite:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Run the live Supabase smoke test (requires network access and `.env`):

```bash
.venv/bin/python smoke_test.py
```

## 5. Start the MCP Server

Local `stdio` mode (default when `PORT` is not set):

```bash
python server.py
```

HTTP mode (used by Render via `render.yaml`, or locally with `--transport http`):

```bash
MCP_AUTH_TOKEN="your-strong-secret" python server.py --transport http --host 0.0.0.0 --port 8000
```

HTTP endpoints:
- `/health` — liveness probe (`200 OK`, unauthenticated).
- `/ready` — readiness probe verifying DB connectivity (`200 OK` or `503 Service Unavailable`, unauthenticated).
- `/mcp` — Streamable HTTP MCP endpoint (protected by `BearerAuthMiddleware` when `MCP_AUTH_TOKEN` is set).

## Security Model

- Dedicated PostgreSQL login role (`asset_mcp_reader`) with `SELECT` only on `public.asset_accounting_records` and `default_transaction_read_only = on`.
- RLS policy targeting only `asset_mcp_reader`.
- Every query runs inside a transaction with `SET TRANSACTION READ ONLY` and `SET LOCAL statement_timeout = <DB_STATEMENT_TIMEOUT_MS>` (default `10000` ms).
- Fixed, parameterised SQL statements with `ILIKE` wildcard escaping and allowlisted `ORDER BY` mappings; no arbitrary-SQL tool.
- `mask_error_details=True` and wrapped `DatabaseError` prevent credential or stack-trace leaks to MCP clients.
- Pure ASGI `BearerAuthMiddleware` using constant-time `secrets.compare_digest` for HTTP deployments.
