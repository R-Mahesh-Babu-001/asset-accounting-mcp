# Asset Accounting Read-Only MCP

A local FastMCP server for the Supabase table `public.asset_accounting_records`.

## Tools

- `get_asset_summary` — counts and total financial amounts.
- `search_assets` — text search with optional lifecycle and cost-center filters.
- `get_asset_record` — fetch one row by database-generated `id`.
- `find_assets_by_fixed_asset` — exact lookup; may return more than one row.
- `get_assets_by_status` — list Capitalized or Retired assets.
- `get_assets_by_cost_center` — list assets for an exact cost center.

All database calls are parameterised `SELECT` statements. Results are capped at 100 rows per page. Monetary `numeric` values are returned as strings to preserve precision.

## 1. Create a Python environment (Ubuntu)

```bash
cd ~/Downloads
mkdir -p asset-accounting-mcp
# Copy/extract this project into ~/Downloads/asset-accounting-mcp
cd ~/Downloads/asset-accounting-mcp
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## 2. Create the dedicated database role

1. Open Supabase Dashboard → your project → SQL Editor → New query.
2. Open `supabase_readonly_role.sql`.
3. Replace `REPLACE_WITH_A_LONG_RANDOM_PASSWORD` with a strong unique password.
4. Run the SQL once as the database owner.
5. Confirm the result has `can_select=true`, all write privileges `false`, and `visible_asset_rows=996`.

This role is not the `postgres`, `anon`, `authenticated`, or `service_role` role. Do not give the project owner password or service-role key to the MCP server.

## 3. Configure the connection

1. In Supabase, click **Connect**.
2. Select **Session pooler** (shared pooler, port 5432). It is IPv4-compatible and is a good local-development choice.
3. Copy the host exactly from the dashboard. Do not guess the pooler host.
4. For a custom role over the shared pooler, the username is `asset_mcp_reader.<PROJECT_REF>`.
5. URL-encode reserved characters in the password.
6. Copy `.env.example` to `.env`, then replace all placeholders in `DATABASE_URL`.

```bash
cp .env.example .env
nano .env
```

Never commit `.env` to Git or paste it into chat.

## 4. Run the test

```bash
python smoke_test.py
```

It should list the six tools and return summary values. For the uploaded workbook, expected values are 996 total records, 909 Capitalized, 87 Retired, historical cost `1339456835.45`, salvage value `135120087.14`, and net book value `709797842.32`.

## 5. Start the MCP server

```bash
python server.py
```

The default transport is stdio. It may look like the terminal is waiting silently; that is normal because it is waiting for an MCP client. Stop it with Ctrl+C.

You can also start it with:

```bash
fastmcp run server.py
```

## Security model

- Dedicated PostgreSQL login role with `SELECT` only on one table.
- RLS policy targets only `asset_mcp_reader`.
- Each tool uses a fixed SQL statement and parameterised values; there is no arbitrary-SQL tool.
- Each query runs in a read-only transaction with a 10-second statement timeout.
- FastMCP tools are marked with `readOnlyHint`; this is advisory metadata, not the security boundary.
- No Supabase service-role key or `postgres` credentials are used by the MCP process.

Start locally over stdio first. Do not expose an unauthenticated HTTP MCP endpoint publicly.

## 6. Connect it to Antigravity CLI / IDE (local stdio)

After `python smoke_test.py` succeeds, register the server with Antigravity. From inside this project folder, run:

```bash
agy mcp add asset-accounting "$(pwd)/.venv/bin/python" "$(pwd)/server.py"
agy mcp list
```

In Antigravity CLI, open the MCP panel with `/mcp` and check that `asset-accounting` is connected and that the six tools are listed. In Antigravity IDE, open the Agent panel menu → MCP Servers → Manage MCP Servers, then inspect/refresh the configuration.

Antigravity's global config is `~/.gemini/config/mcp_config.json`; a workspace config can be placed at `<workspace>/.agents/mcp_config.json`. The local server entry has `command`, `args`, and optionally `cwd`. No database password needs to be put in that JSON because `server.py` reads the project's `.env` file.
