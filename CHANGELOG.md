# Changelog

All notable changes to `asset-accounting-mcp` are documented in this file.

## [2.0.0-dev] - 2026-12-16

### Added
- **New `asset_accounting_mcp` package** built on the official MCP Python SDK v2 (`mcp==2.3.0`), supporting protocol `2026-07-28` over `stdio`.
- **Single-round-trip pagination** using `COUNT(*) OVER()` (`asset_accounting_mcp/db/pagination.py`) and shared `READ ONLY` transactions with `postgresql_readonly=True` and per-transaction `SET LOCAL statement_timeout`.
- **Strict input & output schemas**: `additionalProperties: false` on all tool inputs with recovery guidance for unknown arguments, and Pydantic `outputSchema` models (`PortfolioSummary`, `AssetSearchResult`, `AssetLookup`).
- **Redacted stderr-only logging** (`asset_accounting_mcp/logging_config.py`) that masks URL passwords, Bearer tokens, and key-value secrets.
- **HTTP security hardening** (`server.py`, `auth.py`, `config.py`):
  - Fail-closed `create_app()` requiring `MCP_AUTH_TOKEN` (`>= 32` chars) or JWT validation (`MCP_AUTH_JWT_SECRET` / `MCP_AUTH_JWKS_URL` with mandatory `iss`, `aud`, `exp`).
  - `OriginValidationMiddleware` for DNS-rebinding protection (`ALLOWED_ORIGINS`).
  - Default HTTP bind changed from `0.0.0.0` to `127.0.0.1` (`render.yaml` explicitly sets `HOST=0.0.0.0`).
  - `EnforceHTTPSMiddleware` (`REQUIRE_HTTPS` defaults to `true` for non-loopback hosts).
  - `RateLimitMiddleware` (`RATE_LIMIT_RPM`, default `120` req/min) and security headers (`X-Content-Type-Options: nosniff`, `Cache-Control: no-store`).
  - Constant-time byte comparison in `BearerAuthMiddleware` fixing `TypeError` on non-ASCII `Authorization` headers.
- **Output sanitization** (`sanitize_text()`) stripping ASCII control characters and Unicode bidi overrides from returned database strings and hints.
- **Documentation & CI**: Added `SECURITY.md`, `CHANGELOG.md`, updated `README.md`, and `.github/workflows/ci.yml`.

### Breaking Changes (v1 -> v2 `asset_accounting_mcp`)
1. **Tool renames & consolidation** (9 tools -> 3 `assetacct_*` tools):
   - `get_asset_summary`, `get_asset_status_summary`, `list_cost_centers` -> `assetacct_get_portfolio_summary` (with `group_by='none'|'status'|'cost_center'`).
   - `search_assets`, `get_asset_by_fixed_asset`, `get_asset_by_material`, `get_top_assets` -> `assetacct_search_assets` (with `response_format='concise'|'detailed'`, `sort_by`, `sort_order`).
   - `get_asset_by_id`, `get_asset_by_excel_row` -> `assetacct_get_asset` (pass exactly one of `id` or `excel_row`).
2. **Unknown arguments rejected**: Misspelled or extra tool arguments now return a validation error listing valid arguments instead of being silently ignored.
3. **Empty sum semantics**: Sums over zero matching rows return `null` instead of `"0.00"`.
4. **v2 package is stdio-only**: `python -m asset_accounting_mcp` only supports `stdio`; HTTP deployments continue to use `python server.py --transport http` until v2 HTTP support is added.
5. **HTTP fail-closed & local bind**: `server.py --transport http` refuses to start without `MCP_AUTH_TOKEN` (`>= 32` chars) or JWT config, and `HOST` defaults to `127.0.0.1`.

### Removed
- Removed `test_db.py` (import-time DB side effects) and `smoke_test.py` (replaced by `tests/integration/test_live_database.py`).

### Migration Steps
1. Update client tool references from v1 names to `assetacct_get_portfolio_summary`, `assetacct_search_assets`, and `assetacct_get_asset`.
2. Update client callers to handle `null` (not `"0.00"`) for empty monetary aggregates.
3. For HTTP deployments (`server.py`), ensure `MCP_AUTH_TOKEN` is at least 32 characters (or configure JWT `iss`/`aud`/`secret`/`jwks_url`), set `ALLOWED_ORIGINS` if browser clients are used, and set `HOST=0.0.0.0` only behind a TLS reverse proxy.
4. Run `supabase_readonly_role.sql` in Supabase and switch `DATABASE_URL` to `asset_mcp_reader`.

### Rollback
If you need to revert to the pre-rebuild v1 codebase:
```bash
git checkout before-rebuild
# Or to create a rollback branch without rewriting history:
git checkout -b rollback/before-rebuild before-rebuild
```
Then reinstall dependencies (`pip install -r requirements.txt`) and restart the server.
