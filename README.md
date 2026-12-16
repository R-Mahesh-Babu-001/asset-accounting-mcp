# Asset Accounting Read-Only MCP Server

A read-only Model Context Protocol (MCP) server for querying `public.asset_accounting_records` in PostgreSQL / Supabase.

- **Primary (v2) entrypoint**: `python -m asset_accounting_mcp` (`stdio` transport, built on the official MCP Python SDK `mcp==2.3.0`, protocol `2026-07-28`).
- **HTTP entrypoint**: `python server.py --transport http` (Streamable HTTP on `/mcp`, hardened with fail-closed Bearer/JWT auth, `Origin` validation, HTTPS enforcement, and per-IP rate limiting; used by `render.yaml`).

---

## Setup

### 1. Install dependencies

Using `uv` (recommended):

```bash
uv sync
```

Or with `venv` + `pip`:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

### 2. Provision the read-only PostgreSQL role

1. Open Supabase Dashboard → SQL Editor → New query.
2. Replace `REPLACE_WITH_A_LONG_RANDOM_PASSWORD` in [scripts/supabase_readonly_role.sql](scripts/supabase_readonly_role.sql) and run it once as `postgres`.
3. Confirm `can_select=true`, all write privileges are `false`, and `visible_asset_rows=996`.

### 3. Configure `.env`

```bash
cp .env.example .env
chmod 600 .env
```

Set `DATABASE_URL` to the `asset_mcp_reader.<PROJECT_REF>` Session Pooler connection string (`postgresql+asyncpg://...`). Never commit `.env`.

Verify configuration without starting the server:

```bash
.venv/bin/python -m asset_accounting_mcp --check-config
```

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | *(required)* | `postgresql+asyncpg://user:pass@host:port/db` connection URL. |
| `MCP_SERVER_NAME` | `asset-accounting-mcp` | Reported MCP server name. |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`. Logs go to `stderr` only, redacted. |
| `MAX_RESULTS` | `100` | Maximum page size (`1`–`500`). |
| `DB_SSL_MODE` | `require` | `disable`, `allow`, `prefer`, `require`, `verify-ca`, `verify-full`. |
| `DB_POOL_SIZE` | `1` | SQLAlchemy pool size (`1`–`50`). |
| `DB_MAX_OVERFLOW` | `0` | Pool overflow connections (`0`–`50`). |
| `DB_MAX_CONCURRENCY` | `pool_size + max_overflow` | Client-side concurrency semaphore cap. |
| `DB_CONNECT_TIMEOUT_S` | `8.0` | TCP/TLS connect timeout in seconds. |
| `DB_POOL_TIMEOUT_S` | `10.0` | Pool/semaphore wait timeout in seconds. |
| `DB_STATEMENT_TIMEOUT_MS` | `10000` | Per-transaction `SET LOCAL statement_timeout` in ms. |
| `DB_TOTAL_TIMEOUT_S` | `25.0` | Overall per-call deadline in seconds. |
| `DB_MAX_RETRIES` | `2` | Retries for transient read failures (`0`–`5`). |
| `ASSET_MCP_ENV_FILE` | *(auto-discover)* | Path to `.env` file, or `""` to disable `.env` loading. |
| `HOST` | `127.0.0.1` | HTTP bind address (`server.py` only). Set `0.0.0.0` on PaaS behind TLS. |
| `PORT` | `8000` | HTTP port (`server.py` only). |
| `MCP_AUTH_TOKEN` | *(required for HTTP)* | Static Bearer token (`>= 32` chars) for `server.py --transport http`. |
| `MCP_AUTH_JWT_SECRET` / `MCP_AUTH_JWKS_URL` | `""` | Optional JWT verification (`MCP_AUTH_ISSUER` and `MCP_AUTH_AUDIENCE` required). |
| `ALLOWED_ORIGINS` | `""` | Comma-separated allowed `Origin` headers for HTTP requests. |
| `REQUIRE_HTTPS` | `false` on loopback, `true` otherwise | Reject non-HTTPS requests on `/mcp` and `/ready`. |
| `RATE_LIMIT_RPM` | `120` | Per-client-IP requests per minute (`server.py` HTTP). |

---

## Tools (`asset_accounting_mcp`)

All tools are read-only (`readOnlyHint=true`, `destructiveHint=false`, `idempotentHint=true`, `openWorldHint=false`), reject unknown arguments (`additionalProperties: false`), and return exact decimal strings for monetary columns (NBV is as of `2023-01-31`).

| Tool | Purpose | Key Parameters |
|---|---|---|
| `assetacct_get_portfolio_summary` | Portfolio totals and breakdowns by status or cost center. | `group_by` (`none`\|`status`\|`cost_center`), `status`, `cost_center`, `sort_by`, `limit`, `offset` |
| `assetacct_search_assets` | Paginated search, filtering, and top-N ranking. | `search_text`, `fixed_asset`, `material_number`, `status`, `cost_center`, `sort_by`, `sort_order`, `limit`, `offset`, `response_format` (`concise`\|`detailed`) |
| `assetacct_get_asset` | Fetch all 21 columns of one asset by `id` or `excel_row`. | `id` or `excel_row` (mutually exclusive) |

---

## Client Configuration

### Local (`stdio`, v2 `asset_accounting_mcp`)

Add the following to your MCP client configuration (e.g. `~/.gemini/antigravity/mcp_config.json`):

```json
{
  "mcpServers": {
    "asset-accounting": {
      "command": "/home/rmahesh/Downloads/asset-accounting-mcp/.venv/bin/python",
      "args": ["-m", "asset_accounting_mcp"],
      "env": {
        "ASSET_MCP_ENV_FILE": "/home/rmahesh/Downloads/asset-accounting-mcp/.env"
      }
    }
  }
}
```

### Remote on Render (Streamable HTTP)

Deploy using [render.yaml](render.yaml) (connect the `restructure` branch or merge to `main`, and set `DATABASE_URL` in Render's Environment tab). Then point your MCP client at your Render service URL:

```json
{
  "mcpServers": {
    "asset-accounting-remote": {
      "serverUrl": "https://<your-render-service>.onrender.com/mcp",
      "headers": {
        "Authorization": "Bearer <YOUR_MCP_AUTH_TOKEN>"
      }
    }
  }
}
```

---

## Running Tests

```bash
# Offline unit & stdio protocol tests
.venv/bin/python -m unittest discover -s tests -v

# Live Supabase integration tests (opt-in)
RUN_INTEGRATION=1 .venv/bin/python -m unittest tests.integration.test_live_database -v
```

---

## Troubleshooting

- **`Invalid configuration` at startup**: Run `.venv/bin/python -m asset_accounting_mcp --check-config` to see all missing or malformed variables at once. Ensure `DATABASE_URL` uses `postgresql+asyncpg://` and special characters in the password are percent-encoded.
- **`The database did not respond`**: Check network access to Supabase, verify the project is not paused, and confirm `DB_SSL_MODE` matches your environment.
- **`Refusing to start HTTP MCP server without authentication`**: HTTP mode (`server.py --transport http`) fails closed unless `MCP_AUTH_TOKEN` (`>= 32` chars) or JWT settings are provided.
- **`403 Forbidden origin` / `HTTPS is required` over HTTP**: Set `ALLOWED_ORIGINS` for browser origins, or set `REQUIRE_HTTPS=false` for local non-TLS testing.

---

## Rollback

To roll back to the pre-rebuild state using the `before-rebuild` tag:

```bash
git checkout -b rollback/before-rebuild before-rebuild
pip install -r requirements.txt
```

See [SECURITY.md](SECURITY.md) for the full security architecture and [CHANGELOG.md](CHANGELOG.md) for v1 → v2 migration details.
