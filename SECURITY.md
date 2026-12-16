# Security Policy & Architecture

This document describes the security controls, threat model, and operational requirements for `asset-accounting-mcp`, aligned with the [OWASP MCP Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet) and the [Model Context Protocol Security Best Practices & Authorization Specification](https://modelcontextprotocol.io/llms.txt).

## 1. Architecture & Trust Boundaries

The repository contains two entrypoints:

1. **`asset_accounting_mcp` (v2, `python -m asset_accounting_mcp`)**:
   - **Stdio-only** transport using the official MCP Python SDK (`mcp==2.3.0`).
   - No network listener is exposed.
2. **Legacy HTTP/Stdio Server (`server.py`, `auth.py`, `config.py`, `render.yaml`)**:
   - Supports **Streamable HTTP** for remote deployments (e.g., Render) and stdio.
   - Protected by pure-ASGI security middleware (`RateLimitMiddleware`, `EnforceHTTPSMiddleware`, `OriginValidationMiddleware`, `BearerAuthMiddleware`).

Both connect to a single PostgreSQL database (`public.asset_accounting_records`) and make **no** outbound HTTP requests (no SSRF surface), execute **no** shell commands, and perform **no** file-path operations from tool inputs.

## 2. Implemented Security Controls

### Database & Tool Safety
- **Read-only by construction**: Every query runs inside a `READ ONLY` transaction (`postgresql_readonly=True` in `src/asset_accounting_mcp/services/client.py`; `SET TRANSACTION READ ONLY` in `database.py`), with per-transaction `statement_timeout` (`SET LOCAL statement_timeout`).
- **Least-privilege DB role**: `scripts/supabase_readonly_role.sql` defines `asset_mcp_reader` with `SELECT`-only privileges on `public.asset_accounting_records` and `default_transaction_read_only = on`.
- **SQL injection prevention**: All user inputs are passed as bound parameters. Dynamic SQL identifiers (`ORDER BY`, `GROUP BY`, column lists) are selected exclusively from hardcoded allowlists and verified by `src/asset_accounting_mcp/services/guard.py`. `ILIKE` wildcards (`\`, `%`, `_`) are escaped via `escape_like()`.
- **Strict input schemas**: All tools in `asset_accounting_mcp` reject unknown arguments (`additionalProperties: false` via `forbid_unknown_arguments`) and enforce bounded `limit`, `offset`, and string lengths.
- **Tool annotations**: Every tool sets `read_only_hint=True`, `destructive_hint=False`, `idempotent_hint=True`, `open_world_hint=False`.
- **Output & prompt-injection hygiene**: Database text fields and reflected `cost_center` hints are sanitized via `sanitize_text()` to strip ASCII control characters and Unicode bidirectional override characters.

### HTTP Transport Security (`server.py`, `auth.py`, `config.py`)
- **Fail-closed authentication**: `create_app()` refuses to start without authentication configured.
- **Token validation**:
  - Static `MCP_AUTH_TOKEN` requires at least **32 characters** and is compared with `secrets.compare_digest()`.
  - JWT Bearer authentication (`MCP_AUTH_JWT_SECRET` or `MCP_AUTH_JWKS_URL`) enforces signature verification and mandatory `iss` (`MCP_AUTH_ISSUER`), `aud` (`MCP_AUTH_AUDIENCE`), and `exp` claims, preventing token passthrough and confused-deputy attacks.
  - **OAuth Protected Resource Metadata (`/.well-known/oauth-protected-resource`, M-6)**: Out of scope for the current single-tenant static Bearer / pre-provisioned JWT auth path. Per the MCP Authorization spec, RFC 9728 metadata is required only when operating as an OAuth 2.1 Resource Server with an Authorization Server; this deployment has no OAuth Authorization Server and intentionally returns `401 Unauthorized` (`WWW-Authenticate: Bearer`) rather than advertising a non-existent OAuth flow.
- **Origin validation (DNS rebinding protection)**: `OriginValidationMiddleware` rejects requests with disallowed `Origin` headers (`403 Forbidden`). When `ALLOWED_ORIGINS` is unset, only loopback origins are permitted when bound to loopback; non-loopback binds reject all cross-origin browser requests unless `ALLOWED_ORIGINS` is explicitly configured.
- **Safe local bind default**: `HOST` defaults to `127.0.0.1` (loopback only). Remote PaaS deployments (e.g., `render.yaml`) explicitly set `HOST=0.0.0.0`.
- **HTTPS enforcement**: `REQUIRE_HTTPS` defaults to `true` whenever `HOST` is non-loopback, rejecting plain-HTTP requests (`X-Forwarded-Proto: http` or `scheme != "https"`) on `/mcp` and `/ready` with `403`.
- **Rate limiting**: `RateLimitMiddleware` enforces per-client-IP sliding-window limits (`RATE_LIMIT_RPM`, default `120` req/min) with bounded memory, returning `429 Too Many Requests` and `Retry-After`.
- **Security headers**: Responses include `X-Content-Type-Options: nosniff` and `Cache-Control: no-store`.

### Secrets & Logging
- **Stderr-only redacted logging**: `src/asset_accounting_mcp/utils/logging_config.py` writes only to `stderr` (never `stdout`) and redacts URL passwords, Bearer tokens, key-value secrets, and registered `DATABASE_URL` passwords from all log messages and tracebacks.
- **No secrets in git**: `.env` is gitignored and has never been committed to git history.

## 3. Operational Checklist

1. **Use the read-only DB role**: Run `scripts/supabase_readonly_role.sql` in Supabase and configure `DATABASE_URL` with `asset_mcp_reader` (never the `postgres` owner role).
2. **Verify TLS to PostgreSQL**: Prefer `DB_SSL_MODE=verify-full` (or `verify-ca`) when the CA bundle is available; `require` encrypts transport without verifying the server certificate.
3. **Protect local `.env`**: Restrict permissions (`chmod 600 .env`).
4. **Rotate compromised secrets immediately**: If any `DATABASE_URL` password or `MCP_AUTH_TOKEN` is ever exposed, rotate it in Supabase / Render immediately.
5. **Pin dependencies**: Use `uv.lock` / `pyproject.toml` for reproducible builds.

## 4. Reporting a Vulnerability

Do not open public issues for security vulnerabilities. Report findings privately to the repository maintainers with steps to reproduce and impact details.
