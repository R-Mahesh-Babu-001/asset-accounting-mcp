# AUDIT — asset-accounting-mcp

Audit date: 2026-12-16. No source file was edited; this document is the only file written.
No secret values appear below. Anything I could not confirm is marked **UNVERIFIED**.

## 0. Read this first

The brief's context fields (purpose, API, "what goes wrong", client, runtime) were blank, so I inferred them from the repo and from running it.

**What I audited.** The repo has two states:

| State | What it is |
|---|---|
| `HEAD` (`de2ec3b`, "first commit") | The original server. Code-read, and one fault reproduced (F-1). |
| Working tree (uncommitted: 5 modified files + `auth.py`, `config.py`, `serialization.py`, `pyproject.toml`, `tests/`) | A large partial rewrite already in progress. This is what I ran and audited in depth. |

**Headline results**

1. **The original "tools don't show up" fault is `HEAD`'s transport.** `HEAD/server.py` only ever calls `uvicorn.run(...)`. It never speaks stdio, yet its README tells stdio clients (Antigravity) to launch `python server.py`. Reproduced: the client's `initialize` request got no reply in 15 s, and the process was listening on `0.0.0.0:8000` instead. The working tree already fixes this.
2. **The working tree is functionally healthy.** All 9 tools, the 1 resource and the 1 prompt work against the live database over stdio and HTTP. The 23 offline tests pass. stdout is clean, so stdio is not corrupted.
3. **The real defects are security posture, resilience and latency, not broken tools.**
   - **Critical:** the live `DATABASE_URL` connects as the Supabase **owner role**, not the documented read-only role. That role does not exist in the database.
   - **High:** HTTP auth fails open, an unauthenticated `/ready` route can starve real tool calls, and an unreachable DB hangs a call for 60 s.

## 1. Fingerprint

| Item | Value |
|---|---|
| Purpose (inferred) | Read-only MCP over one Supabase/Postgres table, `public.asset_accounting_records` (fixed-asset register, 996 rows, 21 columns) |
| Language / runtime | Python. venv is 3.14.4; `pyproject` says `>=3.11` (only 3.14 verified) |
| MCP SDK | `fastmcp` **4.2.10** (declared `>=4,<5`), on `mcp` **2.3.0** (transitive, not declared) |
| Other key deps (installed) | SQLAlchemy 2.1.10 (asyncio) + asyncpg 0.32.0, starlette 1.10.0, uvicorn 0.57.0, pydantic 2.14.4, python-dotenv 1.2.4 |
| Transports | `stdio` (default) and Streamable HTTP at `/mcp`. Auto-selects HTTP when `PORT` is set (`config.py:61`) |
| Entry point | `server.py:main()` (`python server.py [--transport stdio\|http]`). HTTP app via `create_app()` (`server.py:630`) |
| Auth: HTTP | Single static shared bearer token (`MCP_AUTH_TOKEN`), pure-ASGI middleware (`auth.py`). `/health` and `/ready` exempt |
| Auth: DB | `DATABASE_URL` via `.env` / env var. Intended role: `asset_mcp_reader` (Session Pooler). **Actual: owner role (see S-1)** |
| Deploy target | Render free web service (`render.yaml`) to Supabase Session Pooler |
| Tests | `tests/` (23 unittest cases, all mocked) + live `smoke_test.py` and `test_db.py` |

## 2. Reproduction log (exact errors; credentials scrubbed)

Environment: project `.venv`, live Supabase DB, round trip to the DB ≈ **0.23 s/statement** from this machine.

| # | Scenario | Result (verbatim) |
|---|---|---|
| R-1 | `HEAD`: `python server.py` driven as a stdio client | No reply to `initialize` in 15 s; stdout 0 bytes; stderr `INFO: Uvicorn running on http://0.0.0.0:8000 (Press CTRL+C to quit)` |
| R-2 | Working tree, stdio, raw JSON-RPC (`initialize`, `tools/list`, `resources/list`, `prompts/list`) | 4/4 valid JSON-RPC replies; **0 extra stdout bytes**; logs only on stderr |
| R-3 | Working tree, offline tests | `Ran 23 tests … OK` |
| R-4 | Unreachable DB (black-hole IP), `get_asset_summary` | **60.2 s** hang, then `ToolError: Unable to reach the database. Check network connectivity and DATABASE_URL.` (server log: `TimeoutError`) |
| R-5 | `DATABASE_URL` malformed (`this is not a url`) | Client sees only `ToolError: Error calling tool 'get_asset_summary'`. Server log: `ArgumentError: Could not parse SQLAlchemy URL from given URL string` |
| R-6 | `DATABASE_URL=postgresql://…` (no `+asyncpg`) | Client: `Error calling tool 'get_asset_summary'`. Server log: `ModuleNotFoundError: No module named 'psycopg'` |
| R-7 | `DB_SSL_MODE=bogus` | Fails only at first query: `ToolError: Database query failed. Check server logs for details.` Log: `InterfaceError: sslmode parameter must be one of: disable, allow, prefer, require, verify-ca, verify-full` |
| R-8 | `DATABASE_URL=""` | `ToolError: DATABASE_URL is not configured. Set DATABASE_URL in your environment or .env file.` (good) |
| R-9 | `MAX_RESULTS=abc` / `MCP_TRANSPORT=sse` | Server dies at import: `ValueError: Environment variable MAX_RESULTS must be an integer, got 'abc'` / `ValueError: MCP_TRANSPORT must be 'stdio' or 'http', got 'sse'`. Client sees `MCPError: Connection closed` |
| R-10 | HTTP, `Authorization: Bearer caf\xe9` (non-ASCII byte) | `HTTP/1.1 500 Internal Server Error`; server log `TypeError: comparing strings with non-ASCII characters is not supported` |
| R-11 | HTTP, **no `MCP_AUTH_TOKEN`**, no auth header, `POST /mcp initialize` | `200` (only a startup warning is logged: "…WITHOUT authentication!") |
| R-12 | HTTP, 10 concurrent unauthenticated `GET /ready`, then one real tool call | Tool call took **17.53 s** (baseline 1.76 s) |
| R-13 | HTTP, `tools/list` with no session id / bogus id / stale id after restart | `400 Bad Request: Missing session ID` / `404 Session not found` / `404 Session not found` |
| R-14 | HTTP, `OPTIONS /mcp` (CORS preflight) and `GET /.well-known/oauth-protected-resource` | both `401` |
| R-15 | HTTP, `POST /mcp/` | `307` redirect to `http://127.0.0.1:<port>/mcp` (Location built from the request host) |
| R-16 | `search_assets limit=500` | Returns **100** items (silently clamped to `MAX_RESULTS`) |

## 3. Inventory — tools, resources, prompts

All entries run through a real stdio subprocess against the live DB. Latency is one sample (cold or warm), in seconds.

| Name | Inputs (validated) | Output | Status | Latency |
|---|---|---|---|---|
| `get_asset_summary` | none | `{total_records, capitalized_records, retired_records, total_historical_cost, total_salvage_value, total_net_book_value}` (money as strings) | **Working** (values match README: 996 / 909 / 87 / 1339456835.45 / 135120087.14 / 709797842.32) | 1.8 warm, 4.6 cold |
| `get_asset_status_summary` | none | list of `{status,total_assets,historical_cost,salvage_value,net_book_value}` | Working | 1.8 |
| `search_assets` | `search_text`≤200, `status`∈{Capitalized,Retired}, `cost_center`≤100, `limit` 1–500 (clamps to 100), `offset`≥0 | paginated envelope `{items,total_count,count,limit,offset,has_more}` | Working; `%`/`_`/`\` escaping verified | 3.3 (count+data), 1.8 if empty |
| `get_asset_by_id` | `asset_id` int ≥1 | `{found, asset}` | Working | 1.8 |
| `get_asset_by_fixed_asset` | `fixed_asset` 1–100, `limit`, `offset` | paginated envelope | Working; whitespace-only gives a `ToolError` | 3.7 |
| `get_asset_by_material` | `material_number` int ≥0, `limit`, `offset` | paginated envelope | Working | 4.1 |
| `get_asset_by_excel_row` | `excel_row` int ≥1 | `{found, asset}` | Working | 1.7 |
| `list_cost_centers` | `limit`, `offset`, `sort_by`∈{cost_center,total_assets,historical_cost,net_book_value} | paginated envelope (4 cost centers exist) | Working (all 4 sorts) | 3.3–3.8 |
| `get_top_assets` | `metric`∈{historical_cost,net_book_value,salvage_value}, `status`, `cost_center`, `limit` 1–50 | list of full rows (wrapped as `{"result":[…]}`) | Working | 1.6–1.8 |
| resource `asset-accounting://schema` | n/a | markdown, 763 chars | Working (static text; not generated from the DB) | n/a |
| prompt `asset_portfolio_review` | `cost_center` (optional) | 1 user message | Working | n/a |
| `/health` (HTTP) | n/a | `200 {"status":"ok",…}` | Working | n/a |
| `/ready` (HTTP) | n/a | `200 {"status","service","total_records"}` / `503` | Works, but see H-2 | ≈1.7–4.9 |

Input validation is strict and good: bad types, out-of-range values, extra args and bad enums all return a clean `ToolError`. Numeric strings (`"5"`) are rejected by design (`strict_input_validation=True`).

## 4. Checklist results (brief item 4)

| Check | Result |
|---|---|
| Logs on stdout (corrupts stdio) | **Pass.** R-2 shows 0 stray stdout bytes. There is no `print(` in `server.py`, `auth.py`, `config.py`, `database.py` or `serialization.py`. Logging is forced to stderr (`server.py:30-37`). Only `smoke_test.py` and `test_db.py` print, and they are scripts. |
| Unpinned dependencies | **Fail** (M-3). Lower bounds only, no lockfile, duplicated in two files, and 3 direct imports are undeclared. |
| Outdated imports | **Pass, fragile.** Importing `server` emits 0 deprecation warnings. `from mcp.types import ToolAnnotations` (`server.py:14`) relies on the transitive `mcp` package, which `fastmcp` does not re-export. |
| Hardcoded secrets | **Pass for the repo.** No credentials in tracked files or git history (`.env` never committed; `.env.example` has placeholders only). **But** `.env` is mode `644` (L-1) and holds the owner-role credential (S-1). |
| Missing validation | Tool inputs: **good**. Config: gaps in `DB_SSL_MODE`, `DATABASE_URL` scheme and token strength (M-4). `HEAD` had almost none. |
| Swallowed errors | Nothing is silently swallowed. Gap: `get_engine()` runs outside the `try` (`database.py:87`), so config errors escape unwrapped (M-4, R-5/R-6). `mask_error_details=True` hides non-`ToolError` detail from clients; details do reach stderr. |
| Missing timeouts | **Partial** (H-3). Statement timeout is set (10 s). No connect timeout, no explicit pool timeout, no per-tool or request timeout. |
| State held in sessions | **Yes** (M-2). Streamable HTTP sessions are in-memory (R-13). There is no other app state beyond the engine and settings singletons. |

## 5. Findings

Severity scale: **Critical** = real exposure or compromise path now; **High** = likely outage or exploitable; **Medium** = correctness, robustness or maintainability risk; **Low** = hygiene.

### Security

**S-1 — CRITICAL — Live DB credential is the owner role; the documented read-only role does not exist.**
- Evidence (read-only introspection through the app's own connection):
  - `DATABASE_URL` in `.env` authenticates as the Supabase `postgres…` owner (not `asset_mcp_reader.<ref>`).
  - That session has `bypass_rls=True` and `INSERT/UPDATE/DELETE/TRUNCATE=True` on the target table, and `CREATE` on schema `public`.
  - It can `SELECT` 45 relations: `auth` (27, including users, sessions, refresh_tokens, mfa_*), `storage` (10), `realtime` (3), `extensions` (2), `vault` (2) and `public` (1, the target table). That is 44 beyond the one table the server needs.
  - `pg_roles` has **no `asset_mcp_reader`** and `pg_policies` has no `asset_mcp_reader_select`. `supabase_readonly_role.sql` was never run against this DB.
- Impact: the only thing keeping the server read-only is the app-level `SET TRANSACTION READ ONLY` (`database.py:92`). I confirmed it is active (`transaction_read_only=on`). Any leak of `.env` or the Render env var, or a future SQL-injection bug, means full owner access, including auth data. `README.md:84-85` and `supabase_readonly_role.sql` describe a boundary that does not exist.
- Files: `.env` (key `DATABASE_URL`, untracked), `README.md:84-85`, `supabase_readonly_role.sql`, `database.py:92`.
- Fix: run the SQL (after setting a real password), switch `DATABASE_URL` to the reader role, and re-run the privilege check. Rotate the owner password if that credential was ever pasted into chat, a ticket or a Render dashboard shared with others. Whether Render uses the same credential is **UNVERIFIED** (I cannot see Render).

**H-1 — HIGH — HTTP auth fails open, and the default bind is all interfaces.**
- `server.py:633-638`: if `MCP_AUTH_TOKEN` is empty the app starts with only a log warning (R-11 shows `200` unauthenticated). `config.py:72` defaults `HOST` to `0.0.0.0` and I saw the socket listening on `0.0.0.0`.
- Together with S-1: anyone who can reach the port can drive 9 read tools over the full table.
- `render.yaml:12-13` does generate a token on Render, which is good. A local `--transport http` run is the exposure.
- Fix: refuse to start HTTP without a token unless an explicit opt-out is set. Default the host to `127.0.0.1` and let `render.yaml` set `0.0.0.0`. Enforce a minimum token length (`config.py:70` accepts any non-empty string, e.g. `a`).

**H-2 — HIGH — Unauthenticated `/ready` can starve real traffic.**
- `server.py:136-152` and `auth.py:24` exempt `/ready`. Each hit runs a full `COUNT(*)` transaction (`database.py:106-114`) on a pool of exactly **one** connection (`DB_POOL_SIZE=1`).
- R-12: 10 concurrent unauthenticated hits delayed a legitimate tool call from 1.76 s to 17.53 s. It also leaks `total_records` to anonymous callers. Render only needs `/health` (`render.yaml:8`).
- Fix: require auth on `/ready` (or remove it), or serve it from a cached result with a short TTL. Never let probes share the tool connection pool.

**M-1 — MEDIUM — Non-ASCII `Authorization` header gives a 500 instead of 401.**
- `auth.py:53` decodes the header as latin-1; `auth.py:63` calls `secrets.compare_digest(str, str)`, which raises `TypeError` on non-ASCII (R-10). Not an auth bypass, but an unauthenticated trigger for a 500 and a traceback. Also, a configured token containing non-ASCII characters can never match.
- Fix: compare as bytes (`compare_digest(a.encode(), b.encode())`) or catch `TypeError` and return 401.

**M-5 — MEDIUM — TLS `require` does not verify the server certificate.**
- `config.py:77` defaults `DB_SSL_MODE=require`; `database.py:35` passes it to asyncpg. In the installed asyncpg, `require` sets `verify_mode = CERT_NONE` (`asyncpg/connect_utils.py:743-744`). Traffic is encrypted but a MITM on the path can impersonate the pooler and capture credentials, which matter more given S-1.
- Fix: use `verify-full` with Supabase's CA. Whether this works through the Supavisor pooler from Render is **UNVERIFIED**.

**M-6 — MEDIUM — Static bearer token only; no OAuth.**
- `/.well-known/*` and CORS preflight return 401 (R-14). Clients that need OAuth discovery or browser access will fail. Header-based clients (Claude Code, Cursor, `mcp-remote`) are fine. Whether claude.ai web connectors will work is **UNVERIFIED**; the "Used in" field was blank. `http_app()` exposes an `auth=` parameter (installed signature) if OAuth is ever needed.

### Reliability / performance

**H-3 — HIGH — No connect or pool timeout: an unreachable DB hangs a tool call for 60 s.**
- `database.py:53-60` sets no `pool_timeout` and no asyncpg `timeout`/`command_timeout`. R-4 measured **60.2 s**. Typical client tool timeouts are shorter, so the user sees "no response". Plausible real-world trigger: a paused or unreachable Supabase project. That cause is **UNVERIFIED**.
- Also: a queued request waits up to SQLAlchemy's default 30 s pool timeout (not reproduced beyond 17.5 s).
- Fix: connect timeout ≈ 5–10 s, explicit `pool_timeout`, and an overall per-tool deadline.

**H-4 — HIGH (usability) — Every call costs about 7–9 network round trips; two-query tools double that.**
- Measured: 0.23 s per statement on an open connection; `execute_query("SELECT 1")` as shipped takes 1.5–1.8 s; a warm checkout plus one statement takes 1.2–1.4 s.
- Cause (`database.py:57,91-95`): `pool_pre_ping` + `SET TRANSACTION READ ONLY` + `SET LOCAL statement_timeout` + the query + commit, each its own round trip. `statement_cache_size=0` (`database.py:32`) makes asyncpg prepare and execute separately. The exact per-RTT breakdown is **UNVERIFIED**; I measured the totals, not the packets.
- `search_assets`, `get_asset_by_fixed_asset`, `get_asset_by_material` and `list_cost_centers` run a separate `COUNT` transaction and then a data transaction (`server.py:317-319, 367-390, 408-431, 478-507`). That costs 3.3–4.1 s and the two reads are not one snapshot, so `total_count` can disagree with `items` if data changes.
- Fix ideas (**UNVERIFIED**, need measuring): `COUNT(*) OVER()` in a single query; drop pre-ping or make it cheap; set read-only and the timeout once per connection (via the dialect's `postgresql_readonly` execution option, connect-time `server_settings`, or a role-level `ALTER ROLE … SET statement_timeout`) instead of per call.

**M-2 — MEDIUM — Stateful HTTP sessions (in memory).**
- R-13: calls without a session id get 400, and any session id from before a restart gets 404 ("Session not found"). `server.py:639` leaves `stateless_http` at its default (`None`). On Render's free plan, idle spin-down (`render.yaml:5`; behaviour **UNVERIFIED**) forces every client to re-initialize. Clients that do not handle the 404 stay broken until reconnected.
- Fix: `http_app(stateless_http=True)`. The parameter exists in the installed signature; its behaviour with this server is **UNVERIFIED**. The server keeps no per-session state, so nothing should be lost.

**M-4 — MEDIUM — Config and error-handling gaps.**
- `database.py:87`: `get_engine()` runs outside the `try`, so `ArgumentError` and `ModuleNotFoundError` bypass `DatabaseError` (R-5, R-6). The client sees an opaque "Error calling tool". `/ready` would probably also 500 (**UNVERIFIED**; I tested only the tool path).
- `config.py:77`: `DB_SSL_MODE` is not validated (R-7); `config.py:68`: the `DATABASE_URL` scheme or driver is not validated.
- `server.py:27`: settings load at import. A bad env var gives "Connection closed" on the client (R-9) with the reason only on stderr.
- Fix: validate eagerly with one clear message, and wrap engine construction in the same error translation.

**M-7 — MEDIUM — `SELECT *` returns every column (about 17k tokens per 100-row page).**
- `server.py:309, 334, 379, 420, 445, 578`. Measured: 684 bytes per row, 68,475 bytes for 100 rows. That includes import-artifact columns (`source_column_d`, `valid_from_excel_serial_duplicate`, Excel serials). A new column added to the table is exposed to the model automatically.
- Fix: an explicit column list, plus a compact or detail option.

### Dependencies / packaging

**M-3 — MEDIUM — Dependencies are not reproducible.**
- `requirements.txt:1-5` and `pyproject.toml:7-13` duplicate the same lower-bound-only list (`fastmcp>=4,<5`; everything else open-ended). There is no lockfile.
- The resolved set contains very new majors (`mcp 2.3.0`, `starlette 1.10.0`, `SQLAlchemy 2.1.10`). Direct imports of `starlette`, `mcp` and `pydantic` are not declared (`server.py:14-18`, `auth.py:9`).
- `requires-python>=3.11` (`pyproject.toml:6`) is verified only on 3.14.4. `pyproject.toml` has no `[build-system]`; whether `pip install .` works with this flat layout is **UNVERIFIED**.
- `render.yaml:6` installs unpinned, with no Python version pin. Render's default version is **UNVERIFIED**.
- Fix: one source of truth, a lockfile (`uv.lock` or hashed pins), upper bounds, declare the direct imports, and pin the Python version on Render.

### Low

| ID | Finding | Where |
|---|---|---|
| L-1 | `.env` is world-readable (`644`); should be `600`. | `.env` |
| L-2 | `limit` schema allows 500 but the server clamps silently to `MAX_RESULTS` (100). The response echoes the effective limit, but the schema and the description at `server.py:254` mislead. | `server.py:104-105, 253-254, 356, 401, 463` |
| L-3 | `format_monetary(None)` returns `"0.00"`, turning NULL into zero. The NBV column is as of 2023-01-31, but outputs are named `net_book_value` without the date. | `serialization.py:38-42`, `server.py:63, 177-185` |
| L-4 | `logger.exception` logs the full SQLAlchemy error, including `[SQL]` and `[parameters]` (user search text), to stderr. | `database.py:99, 102` |
| L-5 | `POST /mcp/` returns a 307 whose `Location` is built from the request host. Behind Render's proxy it may come out as `http://`. **UNVERIFIED** on Render. | R-15 |
| L-6 | `HOST` is an environment-variable name that shells and CI sometimes pre-set to a hostname, so it could be misused as the bind address. **UNVERIFIED**. | `config.py:72` |
| L-7 | `test_db.py` runs `asyncio.run(main())` at import (no `__main__` guard, no engine disposal) and duplicates `smoke_test.py`. A test runner that collects it would hit the live DB. | `test_db.py:13` |
| L-8 | `supabase_readonly_role.sql` is not idempotent (`CREATE ROLE`, no `IF NOT EXISTS`) and sets no role-level `statement_timeout`. | `supabase_readonly_role.sql:5-12` |
| L-9 | The offline suite never exercises the live failure modes found here (non-ASCII header, unreachable DB, fail-open, role privileges). | `tests/` |
| L-10 | Two tools return bare lists, which FastMCP wraps as `{"result":[…]}`. Informational. | `server.py:193, 527` |

## 6. What the working tree already fixes versus `HEAD`

These were read from `HEAD`, not all executed, apart from R-1. Do not redo them.

- **Transport:** `HEAD` was HTTP-only, so stdio clients got no handshake (R-1). The working tree supports stdio and HTTP.
- **Read-only guard:** `HEAD` used `engine.connect()` with no read-only transaction and no statement timeout, although its README claimed both. The working tree adds both.
- **Config:** `HEAD` raised `RuntimeError` at import if `DATABASE_URL` was missing, which kills a stdio server before it can answer. `HEAD` also hardcoded `ssl=require` and the pool settings.
- **Auth middleware:** `HEAD` used `BaseHTTPMiddleware` (buffers streaming responses) and compared the whole header with `compare_digest` (same `TypeError` class as M-1). The working tree uses pure ASGI.
- **Tools:** `HEAD` had no `ToolAnnotations`, no pagination metadata, no `ILIKE` escaping, bare-list returns, `SUM` returned as `None` when empty, and a `list_cost_centers` hard-capped at 100 with no paging. The working tree fixes all of these.
- **README:** `HEAD` listed tools that never existed (`get_asset_record`, `find_assets_by_fixed_asset`, `get_assets_by_status`, `get_assets_by_cost_center`) and said "six tools". The working tree README matches the code.

## 7. Module verdicts

| Module | Verdict | Reason |
|---|---|---|
| `serialization.py` | **KEEP** | Small, correct, tested. Only the NULL-to-`0.00` semantics (L-3) are worth a decision. |
| `tests/` (4 files, 23 tests) | **KEEP, extend** | Good mocked coverage. Add tests for L-9, a real-role integration test, and the HTTP security cases. |
| `smoke_test.py` | **KEEP** | Move under `tests/` as an opt-in integration test. |
| `supabase_readonly_role.sql` | **KEEP + FIX, then run it** | Correct design, never applied (S-1). Make it idempotent and add a role `statement_timeout` (L-8). |
| `.env.example` | **KEEP** | Placeholders only. |
| `auth.py` | **FIX** | Fix M-1; add a minimum token length; decide on the exempt paths (H-2). |
| `config.py` | **FIX** | Validation (M-4), safe host default (H-1), token strength, SSL mode (M-5). |
| `database.py` | **FIX** | Timeouts (H-3), round trips and one-query count+data (H-4), engine errors inside the `try` (M-4), TLS verification (M-5). |
| `server.py` | **FIX** | Keep the tool surface and annotations. Fix fail-open (H-1), `/ready` (H-2), `stateless_http` (M-2), `SELECT *` (M-7), `limit` schema (L-2); split tools from wiring. |
| `requirements.txt` + `pyproject.toml` | **FIX** | Collapse to one source plus a lockfile (M-3). |
| `render.yaml` | **FIX** | Pin Python, set `HOST`, require auth, and consider a paid plan or keep-alive (spin-down, **UNVERIFIED**). |
| `README.md` | **FIX** | Its security claims become true only after S-1; update the endpoint and auth notes after H-1/H-2. |
| `.env` (not in git) | **FIX** | Swap to the reader credential (S-1) and `chmod 600` (L-1). |
| `test_db.py` | **DELETE** | Import-time side effects, duplicates `smoke_test.py` (L-7). |

## 8. Suggested order for the rebuild

1. **S-1:** apply the read-only role and switch the credential, then verify with the privilege query. Nothing else matters as much.
2. **H-1, H-2, M-1:** harden the HTTP surface. It is small and self-contained.
3. **H-3, H-4, M-4:** the database layer, including timeouts and single-round-trip queries. Measure before and after (baselines in section 3).
4. **M-2, M-3, M-7, then the Low items.**

The tool names, schemas and annotations are sound and should stay stable so existing client configs keep working.

## 9. UNVERIFIED (consolidated)

- Whether Render's `DATABASE_URL` is the same owner credential as local `.env` (S-1).
- Real-world cause of "no response" (a paused Supabase project is plausible, H-3). I simulated only a black-hole host.
- Wrong-password behaviour against the real pooler. I deliberately did not hammer the live DB with bad credentials.
- `verify-full` TLS through Supavisor from Render (M-5).
- `stateless_http=True` behaviour with this server (M-2); Render free-tier spin-down and cold-start impact.
- The per-round-trip breakdown behind H-4, and every proposed latency fix.
- `/ready` behaviour when `DATABASE_URL` is malformed (M-4).
- Redirect scheme behind Render's proxy (L-5); `HOST` env collision (L-6).
- Python 3.11–3.13 compatibility; `pip install .` packaging (M-3).
- HTTP Origin / DNS-rebinding protection: `host_origin_protection` and `allowed_origins` default to `None`; I did not test them with a valid token.
- Behaviour of `HEAD`'s tools (I executed only its transport, R-1).
- Client-specific behaviour (Claude, Cursor, Antigravity): none tested; the "Used in" field was blank.

## 10. How this was produced

- Read: every tracked file, every working-tree file and the `HEAD` versions. `.env` was inspected for key names and URL shape only (driver, role class, host class, port); no value was printed.
- Ran: offline tests; stdio raw JSON-RPC; a `fastmcp` client over a stdio subprocess against the live DB (all tools plus edge cases); read-only catalog queries and timing (each in a `READ ONLY` transaction via the app's own `execute_query`); failure-mode launches with throwaway or local URLs; HTTP probes on a local port with a throwaway token; `HEAD` in a scratch copy with a dummy URL.
- Probe scripts live in the session scratchpad and are not part of the repo.
- No process I started is still running, and `git status` is unchanged apart from this file.


## 11. Remediation Status (`fix-open-items`)

| ID | Status | Evidence |
|---|---|---|
| **S-1** | **Blocked (manual DB step)** | Live catalog query returned `is_reader_role=False`, `can_insert=True`, `reader_role_exists=False` (`tx_ro=on` active). `supabase_readonly_role.sql` is now idempotent; `test_reader_role_is_active_and_cannot_write` added in `tests/integration/test_live_database.py` (awaiting user SQL run + `DATABASE_URL` swap). |
| **H-1** | **Fixed** | `server.py:create_app()` fails closed without auth; `config.py` defaults `HOST=127.0.0.1`; `BearerAuthMiddleware` enforces `>= 32` chars (`tests/test_auth_and_http.py`). |
| **H-2** | **Fixed** | `/ready` remains open for probes while enforcing `EnforceHTTPSMiddleware` and `RateLimitMiddleware` (`test_ready_applies_https_and_rate_limit_while_open_for_probes`). |
| **H-3** | **Fixed (v2)** | `asset_accounting_mcp/db/client.py` + `engine.py` enforce connect, pool, statement, and total timeouts (`test_database_down_is_a_clean_actionable_tool_error_without_leaks`). |
| **H-4** | **Fixed (v2)** | `asset_accounting_mcp/db/pagination.py` uses `COUNT(*) OVER()` in one `READ ONLY` snapshot transaction (`postgresql_readonly=True`). |
| **M-1** | **Fixed** | `auth.py` compares UTF-8 bytes (`secrets.compare_digest`); `test_non_ascii_authorization_header_returns_401_not_500` returns `401`. |
| **M-2** | **Fixed** | `server.py` passes `stateless_http=True` to `mcp.http_app(...)`; `test_stateless_http_across_separate_app_instances` passes across two `TestClient` instances. |
| **M-3** | **Fixed** | `requirements.txt` exported from `uv.lock` with `--hash=sha256:...`; `render.yaml` uses `pip install --require-hashes -r requirements.txt` (`tests/unit/test_packaging_pins.py`). |
| **M-4** | **Fixed (v2)** | `asset_accounting_mcp/config.py` validates env vars eagerly; `client.py` maps driver/SQLAlchemy errors to `AppError`. |
| **M-5** | **Blocked (CA file needed)** | Added `DB_SSL_CA_FILE` + `verify-full`/`verify-ca` `ssl.SSLContext` support (`tests/unit/test_ssl_ca_config.py`). Default remains `require` because the Supabase CA file is not in the workspace. |
| **M-6** | **Fixed (documented out of scope)** | JWT (`iss`, `aud`, `exp`) added in `auth.py`; `/.well-known/oauth-protected-resource` documented out of scope for static Bearer auth in `SECURITY.md` (`test_oauth_protected_resource_metadata_is_not_exposed_for_static_bearer`). |
| **M-7** | **Fixed (v2)** | `asset_accounting_mcp/db/repository.py` uses explicit column lists (`CONCISE_COLUMNS` / `DETAILED_COLUMNS`). Legacy `server.py` retains `SELECT *` for v1 compatibility. |
| **L-1** | **Fixed** | `chmod 600 .env` applied (`600`). |
| **L-2, L-3, L-4, L-9, L-10** | **Fixed (v2)** | `max_results` schema cap, `null` empty sums, `as_of_nbv`, redacted `stderr` logging, failure-mode tests in `tests/`. |
| **L-5** | **Not fixed (verify on Render)** | `POST /mcp/` trailing-slash `307` `Location` scheme behind Render's TLS proxy must be verified on Render. |
| **L-6** | **Not fixed (verify on Render)** | `HOST` env var collision in shell/CI must be verified on Render. |
| **L-7** | **Fixed** | `test_db.py` (and `smoke_test.py`) deleted. |
| **L-8** | **Fixed** | `supabase_readonly_role.sql` made idempotent (`DO $$ ... IF NOT EXISTS`, `DROP POLICY IF EXISTS`) with `ALTER ROLE asset_mcp_reader SET statement_timeout = '10000'` (`tests/unit/test_readonly_role_sql.py`). |
