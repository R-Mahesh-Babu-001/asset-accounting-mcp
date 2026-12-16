# PLAN — asset-accounting-mcp rebuild

Status: **DRAFT, waiting for your approval. No code has been changed.** The only files written this session are `AUDIT.md` and this file.
Date: 2026-12-16. Inputs: `AUDIT.md`, the MCP 2026-07-28 spec pages, the Python SDK docs, Anthropic's "Writing tools for agents", and new probes of the running server (section 2).

## 0. Sources, and what I could not read

| Source | Read? |
|---|---|
| MCP spec 2026-07-28: overview, changelog, `server/tools`, `server/discover`, `basic/versioning`, `basic/transports/streamable-http`, `basic/authorization` (index) | Yes |
| `llms.txt` index | Yes (used to find pages; titles only) |
| Anthropic, *Writing tools for agents* | Yes |
| Python SDK `docs/whats-new.md` | Yes, but through a summarising fetcher. It does not state the minimum Python version or how supported versions are declared. |
| Python SDK `docs/migration.md` | **Partly.** The GitHub page returned only page chrome. The raw file is 194,144 characters and I read the first ~100,000. The sections on the low-level server, server-side auth, custom routes and testing were in the unread half. I covered those gaps by reading the installed SDK source and by probing (section 2). |
| TypeScript pages | Not applicable (repo is Python). |
| Spec pages not read: `basic/authorization/*` sub-pages, MRTR, subscriptions, caching, pagination, tasks extension | Not needed for this server (see section 9). |

## 1. What changed in the spec (2026-07-28) that matters here

All from the changelog and pages above.

1. **No handshake, no sessions.** `initialize` and `Mcp-Session-Id` are gone. Every request carries `io.modelcontextprotocol/protocolVersion` and `clientCapabilities` in `_meta`. Servers **MUST** implement `server/discover`.
2. **HTTP headers are mandatory:** `MCP-Protocol-Version`, `Mcp-Method`, and `Mcp-Name` (for `tools/call`). A header/body mismatch is HTTP 400 with `-32020`. An unsupported version is HTTP 400 with `-32022` and `data.supported`.
3. **Streamable HTTP:** the GET stream and SSE resumability are removed. A modern-only server answers GET/DELETE with 405 and ignores `Mcp-Session-Id`.
4. **Security MUSTs:** validate `Origin` on every connection (403 if present and invalid); servers **SHOULD** bind to localhost when run locally; tools spec says servers **MUST** validate inputs, apply access controls, **rate-limit tool invocations**, and sanitize outputs.
5. **Results:** every result has `resultType`. `tools/list`, `server/discover` and other list results require `ttlMs` and `cacheScope`. `tools/list` **SHOULD** have deterministic order.
6. **Errors:** input-validation failures and API failures are **tool execution errors** (`isError: true`), written so the model can self-correct. Protocol errors are for unknown tools and malformed requests.
7. **Schemas:** `inputSchema`/`outputSchema` may use any JSON Schema 2020-12; `structuredContent` may be any JSON value. A tool returning structured content **SHOULD** also return it as serialized text.
8. **Deprecated:** Roots, Sampling and MCP-level Logging; HTTP+SSE transport; Dynamic Client Registration (now Client ID Metadata Documents).
9. **Moved out of core:** Tasks (now an extension). Server-initiated requests are replaced by MRTR (`InputRequiredResult`). Neither applies to a read-only query server.
10. **Authorization is OPTIONAL.** For HTTP it **SHOULD** follow the OAuth 2.1 resource-server spec (RFC 9728 metadata, audience-bound tokens). For stdio it **SHOULD NOT**; credentials come from the environment. A static shared token is not a mechanism the spec defines.

## 2. New evidence from probing the current stack (changes AUDIT)

Probe scripts are in the session scratchpad; step S6 turns them into permanent tests.

| # | Finding | Effect |
|---|---|---|
| P-1 | `fastmcp 4.2.10` (built on the official `mcp 2.3.0`) **already serves 2026-07-28 and legacy clients on the same endpoint.** `server/discover` works. `tools/list` returns `resultType`, `ttlMs`, `cacheScope`. `-32020` and `-32022` errors have the right shape. Legacy `initialize` (2025-06-18) still works. | **No SDK migration is needed to speak the new protocol.** |
| P-2 | **Origin and Host are not validated.** `Origin: http://evil.example` with a valid token gets 200; a spoofed `Host` gets 200. | Spec **MUST** violated. This resolves the item I marked UNVERIFIED in AUDIT. New finding **S-2 (High)**. |
| P-3 | `host_origin_protection=True` with `allowed_hosts`/`allowed_origins` gives 403 for a bad Origin, 421 for a bad Host, and 200 for no Origin or an allowed Origin (in-process test). | Fix is available in the SDK. |
| P-4 | `stateless_http=True`: legacy `initialize` issues no session id; legacy `tools/list` works without one; GET and DELETE return 405; modern requests unaffected. | Fixes AUDIT M-2 for legacy clients. **Correction to AUDIT M-2:** modern-era clients never had sessions; the 400/404 I reproduced applies only to legacy-era clients. |
| P-5 | Capabilities are advertised unconditionally: `tools/prompts/resources.listChanged: true`, `resources.subscribe: true`, `logging: {}`, `extensions: io.modelcontextprotocol/ui`. This server never changes its lists and sends no notifications. | Inaccurate. `logging` is deprecated. |
| P-6 | `ttlMs: 0` on `server/discover` and `tools/list` today. `FastMCP(cache_ttl=3600, cache_scope="private")` works. | Free win; clients can cache the static tool list. |
| P-7 | `annotations={...}` accepts a plain dict, so `from mcp.types import ToolAnnotations` (AUDIT "outdated imports") is removable. | Drops an undeclared direct dependency on `mcp`. |
| P-8 | Invalid input returns HTTP 200 with `isError: true`, which is spec-correct. But the text is raw pydantic output (`1 validation error for call[get_asset_by_id] … https://errors.pydantic.dev/…`). An unknown tool also returns a result object rather than a `-32602` error. | Messages are not actionable (see Anthropic guidance). Unknown-tool behaviour deviates from the spec; it is the SDK's, so we only test and document it. |
| P-9 | A modern body without the `MCP-Protocol-Version` header falls into the legacy path: 400 "Missing session ID", with an `Mcp-Session-Id` header present on that 400. | Spec allows this only for pre-2025-06-18 clients. Retest after `stateless_http`. |
| P-10 | `discover.supportedVersions` and the `-32022` `data.supported` list only `["2026-07-28"]`, although legacy `initialize` works. | Harmless for modern clients; document it, test it. |
| P-11 | The SDK's `StaticTokenVerifier` is documented "for testing and development… never use in production" and uses a dict lookup (not constant-time). `TokenVerifier` is the base class to subclass. SDK has `JWTVerifier`, `IntrospectionTokenVerifier` and a `SupabaseProvider` for a future OAuth phase. | Shapes the auth decision (section 3.4). |

## 3. Decisions

### 3.1 Language and SDK

- **Keep Python.** AUDIT gives no reason to leave it.
- **Target: `fastmcp>=4.2.10,<5`** (lockfile pins 4.2.10) on **`mcp 2.3.0`** (`>=2.3,<3`, pulled in by `fastmcp-slim`; locked). Python `>=3.11` (fastmcp's floor); test on 3.14.4 (verified) plus the lowest version we claim.
- **Reasons**
  1. P-1: it already serves both protocol eras; switching gains nothing on the wire.
  2. The code relies on `FastMCP` features (`mask_error_details`, `strict_input_validation`, `custom_route`). The official `MCPServer` constructor in the installed `mcp 2.3.0` has no parameters with those names (UNVERIFIED whether it handles them another way). Moving means rewriting `server.py` and every test for no functional gain.
  3. The tool logic will be plain async functions over Pydantic models, so a later port to `mcp.server.MCPServer` is mechanical (about one file).
- **Risk and mitigation:** `fastmcp` is a third-party layer (PrefectHQ) and could lag the spec. The protocol-conformance suite (S6) fails on drift, and the lockfile prevents surprise upgrades.
- **Not chosen:** `mcp>=1.28,<2` (v1 maintenance line, no 2026-07-28); official `MCPServer` now (see 2 above).

### 3.2 Transport

| Transport | Decision | Why |
|---|---|---|
| stdio | **Keep, default for local use** | Simplest trust boundary. Same server answers both eras (tested in S6). |
| Streamable HTTP, `/mcp` | **Keep, for the remote (Render) deployment** | `stateless_http=True` + `json_response=True` so no per-connection state, no session stickiness, plain JSON bodies behind Render's proxy (P-4; `json_response` verified in-process). |
| HTTP+SSE (2024-11-05) | **Do not offer** | Deprecated; the server never offered it. |

HTTP behaviour to implement: bind `127.0.0.1` by default (Render sets `0.0.0.0` explicitly); `host_origin_protection=True` with `ALLOWED_HOSTS`/`ALLOWED_ORIGINS` (P-3); `GET`/`DELETE` → 405; `cache_ttl` on lists (P-6); capabilities set honestly (P-5; mechanism UNVERIFIED, see section 10).

### 3.3 Database credential (gate)

AUDIT S-1 is a prerequisite for anything else being trustworthy: the live `DATABASE_URL` is the owner role and `asset_mcp_reader` does not exist. **Gate G0, done by you in Supabase** (I cannot reach the dashboard): run `supabase_readonly_role.sql` with a real password, switch `DATABASE_URL`, rotate the owner password if it was ever shared. The integration test in S4 asserts the privileges, so the gate is verified, not trusted.

### 3.4 Auth

| Layer | Decision | Reason |
|---|---|---|
| stdio | No protocol auth. Credentials from env/`.env`. | Spec: stdio **SHOULD NOT** use the HTTP auth flow. |
| HTTP, **Phase 1 (this plan)** | Static bearer token, **fail-closed** (server refuses to start HTTP without `MCP_AUTH_TOKEN` of ≥32 chars unless `ALLOW_UNAUTHENTICATED_HTTP=1`). Implemented as a small `TokenVerifier` subclass using `hmac.compare_digest` on bytes, passed to the SDK `auth=`, replacing the hand-written ASGI middleware (`auth.py`). `/health` public and static; `/ready` removed from the public surface. | Single tenant, header-capable clients. Fixes H-1, H-2, M-1 and removes custom security code. Whether the SDK challenge/exemptions behave as needed is **UNVERIFIED**; S5 tests it and falls back to a fixed middleware if not. |
| HTTP, **Phase 2 (not in this plan)** | OAuth 2.1 resource server (RFC 9728 metadata, audience validation) via `JWTVerifier`, possibly `SupabaseProvider`. | Only if you need clients that cannot send a custom header (e.g. web connectors; **UNVERIFIED** which clients you use). Large scope and needs an authorization server; DCR is deprecated in favour of Client ID Metadata Documents. |

Also required by the tools spec (**MUST**): **rate limiting** of tool invocations. Add a small per-token limit plus a concurrency cap on DB calls in S5.

### 3.5 Python and deployment pinning

`.python-version` + `requires-python`, `uv.lock` (exact versions), and `render.yaml` pinning Python. Which versions Render supports is **UNVERIFIED**; S1 checks before pinning.

## 4. Folder structure

The "API client" for this server is the Postgres access layer (`db/`).

```
asset_accounting_mcp/
  __init__.py
  __main__.py            # `python -m asset_accounting_mcp [--transport stdio|http]`
  server.py              # SERVER SETUP: build_server() — FastMCP(...), register tools/resources/prompts,
                         #   cache hints, capabilities, instructions
  http_app.py            # ASGI app: stateless_http, json_response, Origin/Host protection,
                         #   auth hook, /health, rate limit
  auth.py                # StaticBearerVerifier(TokenVerifier) — constant-time, bytes
  config.py              # CONFIG: Settings.from_env(), eager validation, one-line failure messages
  errors.py              # ERRORS: AppError hierarchy (DatabaseUnavailable, Timeout, NotFound, BadRequest…),
                         #   to_tool_error() → actionable, secret-free text
  models.py              # Pydantic input/output models, enums (Status, GroupBy, SortBy, ResponseFormat)
  serialization.py       # KEEP as is (+ NULL-vs-"0.00" decision)
  tools/
    __init__.py          # register_all(server, repo)
    portfolio.py         # get_portfolio_summary
    assets.py            # search_assets, get_asset
    legacy.py            # deprecated aliases for the 9 old names (removed in release N+1)
  db/                    # API CLIENT
    engine.py            # engine lifecycle, connect/pool/statement timeouts, TLS mode
    queries.py           # SQL builders; every ORDER BY / GROUP BY comes from an allowlist
    repository.py        # AssetRepository: typed methods returning models; one round trip per call
  resources.py           # asset-accounting://schema
  prompts.py             # asset_portfolio_review
tests/
  unit/                  # config, errors, serialization, queries, models
  protocol/              # both eras over HTTP + stdio; snapshot of tools/list
  security/              # regression tests for AUDIT R-4…R-15, Origin/Host, rate limit
  integration/           # opt-in (RUN_INTEGRATION=1), reader role only
  snapshots/             # legacy_tools_list.json, tools_list.json, legacy_outputs/
  eval/                  # optional agent-eval tasks (section 8, S10)
pyproject.toml  uv.lock  .python-version  render.yaml  README.md  AUDIT.md  PLAN.md
```

Deleted: `test_db.py`, `requirements.txt` (Render installs from the lock via `uv export` or `uv sync`, decided in S1), root `server.py`/`database.py`/`config.py`/`auth.py` (moved). `smoke_test.py` moves to `tests/integration/`.

## 5. Final tool list

Design basis (Anthropic guidance): consolidate by user task, not by query; distinct non-overlapping purposes; token-efficient defaults with a `response_format` switch; actionable errors; descriptions written like onboarding a new hire. **9 tools become 3.** Every tool: `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`, `openWorldHint: false`, plus a `title`. All outputs are **objects** with a real `outputSchema` (no `{"result":[…]}` wrapping), and each also returns the JSON as a text block.

Shared facts every description states: money fields are exact decimal **strings**; the data has **no currency column**; net book value is **as of 2023-01-31**; statuses are `Capitalized` and `Retired`.

### 5.1 `get_portfolio_summary` — "How big is the register, and how is it split?"

Totals for the whole register or a filtered slice, optionally broken down by status or cost center. Also the way to discover valid `cost_center` values.

| Input | Type | Default | Notes |
|---|---|---|---|
| `group_by` | enum `none`, `status`, `cost_center` | `none` | |
| `status` | enum `Capitalized`, `Retired`, or null | null | filter |
| `cost_center` | string ≤100 | "" | exact-match filter |
| `sort_by` | enum `cost_center`, `total_assets`, `historical_cost`, `net_book_value` | `cost_center` | only when `group_by=cost_center`; metrics sort descending |
| `limit`, `offset` | int 1–`MAX_RESULTS` (default 100), int ≥0 | 100, 0 | only when `group_by≠none` |

Output (`outputSchema`): `{ as_of_nbv: "2023-01-31", filters: {status, cost_center}, totals: {asset_count, capitalized_count, retired_count, historical_cost, salvage_value, net_book_value}, groups: null | [{key, asset_count, historical_cost, salvage_value, net_book_value}], pagination: null | {total_groups, count, limit, offset, has_more}, hint: string|null }`. Sums over zero rows are `null` (today they become `"0.00"`; see L-3).

Errors (all `isError: true` unless noted):
- Invalid enum or out-of-range value: names the allowed values ("`group_by` must be one of none, status, cost_center").
- Unknown `cost_center`: **not an error**; zero totals plus a `hint` listing the valid cost centers.
- Database unreachable or timed out: "The database did not answer within N s. Retry once; if it persists the database may be paused." No hostnames, no driver text.

### 5.2 `search_assets` — "Find assets, or rank them"

Find asset records by free text, exact identifiers, or filters; sort by a financial metric to get "top N"; paginated.

| Input | Type | Default | Notes |
|---|---|---|---|
| `search_text` | string ≤200 | "" | case-insensitive substring on asset, fixed_asset, descriptions, material (`%`/`_`/`\` escaped); **same name as today** |
| `fixed_asset` | string ≤100 | "" | exact match |
| `material_number` | int ≥0 | null | exact match |
| `status` | enum or null | null | |
| `cost_center` | string ≤100 | "" | exact match |
| `sort_by` | enum `source_row`, `historical_cost`, `net_book_value`, `salvage_value` | `source_row` | |
| `sort_order` | enum `asc`, `desc`, or null | null | null = natural order (`asc` for `source_row`, `desc` for metrics) |
| `limit` | int 1–`MAX_RESULTS` | 20 | schema maximum equals the real cap (fixes L-2) |
| `offset` | int ≥0 | 0 | |
| `response_format` | enum `concise`, `detailed` | `concise` | |

Output: `{ items, total_count, count, limit, offset, has_more, next_offset: int|null, response_format, hint: string|null }`. `concise` rows are a subset of `detailed` with the **same column names** (proposed: `id, source_excel_row, asset, fixed_asset, asset_desc, individual_material, cost_center, fixed_asset_life_cycle_status, historical_cost, salvage_value, nbv_on_2023_01_31`). `detailed` returns all 21 columns, i.e. exactly today's row shape. The concise column set is a proposal; S8 confirms it against real tasks, with a size target of at most 40% of today's 684 bytes/row (a goal, not a measurement).

Errors:
- Whitespace-only `fixed_asset`/`search_text`: treated as not provided.
- Zero matches: **not an error**; `items: []` and a `hint` ("0 matches. Check spelling of `cost_center` (valid: …) or widen the filters.").
- `offset` ≥ `total_count`: empty page plus `hint` with the last valid offset.
- Database errors: as above.

### 5.3 `get_asset` — "Show me everything about this one asset"

Full record for one asset when you already have its identifier.

| Input | Type | Notes |
|---|---|---|
| `id` | int ≥1 | database primary key |
| `excel_row` | int ≥1 | original spreadsheet row (`source_excel_row`) |

Exactly one of the two must be given.

Output: `{ found: bool, asset: {…all 21 columns…} | null, hint: string|null }`.

Errors:
- Neither or both identifiers: "Provide exactly one of `id` or `excel_row`."
- Not found: **not an error**; `found: false` and a hint to use `search_assets`.
- Database errors: as above.

### 5.4 Resource and prompt (kept)

- Resource `asset-accounting://schema`: kept; text updated to describe the three tools, the NBV as-of date, money-as-string, no currency. An integration test compares its column list with `information_schema`.
- Prompt `asset_portfolio_review(cost_center?)`: kept; steps rewritten to call the new tools.
- No `resources/templates`, no subscriptions, no tasks, no elicitation, no sampling.

## 6. Old → new mapping (every rename or removal is a **BREAKING CHANGE**)

| Old tool | New | Change | Breaking? |
|---|---|---|---|
| `get_asset_summary` | `get_portfolio_summary` (`group_by="none"`) | Renamed. Output is nested under `totals`. Empty sums become `null` instead of `"0.00"`. | **BREAKING** (rename + output) |
| `get_asset_status_summary` | `get_portfolio_summary` (`group_by="status"`) | Removed. List becomes `groups[]` (`status`→`key`, `total_assets`→`asset_count`). | **BREAKING** |
| `list_cost_centers` | `get_portfolio_summary` (`group_by="cost_center"`) | Removed. `items`→`groups`; `total_count`→`pagination.total_groups`; `total_*` fields renamed. | **BREAKING** |
| `search_assets` | `search_assets` | Same name; all old inputs keep their names. New optional inputs. **Default `response_format=concise` drops about 10 fields from each item**; `limit` schema maximum falls from 500 to 100 (it was already clamped to 100). | **BREAKING for output** (restore with `response_format="detailed"`); inputs compatible |
| `get_asset_by_id` | `get_asset(id=…)` | Removed. | **BREAKING** |
| `get_asset_by_excel_row` | `get_asset(excel_row=…)` | Removed. | **BREAKING** |
| `get_asset_by_fixed_asset` | `search_assets(fixed_asset=…)` | Removed. Default page 20, not 100. | **BREAKING** |
| `get_asset_by_material` | `search_assets(material_number=…)` | Removed. Default page 20, not 100. | **BREAKING** |
| `get_top_assets` | `search_assets(sort_by=…, sort_order="desc", limit=…)` | Removed. Returns the standard envelope instead of `{"result":[…]}`; limit 1–50 becomes 1–`MAX_RESULTS`. | **BREAKING** |
| resource `asset-accounting://schema`, prompt `asset_portfolio_review` | same | Text changes only. | No |

**Other breaking changes (operational, not tools):**

| Change | Who is affected |
|---|---|
| HTTP refuses to start without a ≥32-character `MCP_AUTH_TOKEN` (escape hatch: `ALLOW_UNAUTHENTICATED_HTTP=1`). | Anyone running local HTTP with no token. |
| Default bind `0.0.0.0` → `127.0.0.1`. | LAN access to a locally run HTTP server. |
| `/ready` is no longer public (removed or behind the token). | Anything that polls it. Render uses `/health`, which stays. |
| Origin/Host allowlists (`ALLOWED_HOSTS`, `ALLOWED_ORIGINS`) are enforced. A request with an Origin not on the list gets 403, a wrong Host 421. | Browser-based clients; Render hostname must be listed. Non-browser clients send no Origin and are unaffected. |
| `DB_SSL_MODE`, `DATABASE_URL` scheme and token strength validated at startup; bad values fail with one clear line. | Misconfigured deployments (previously failed late or opaquely). |
| Error text changes (clean messages, no pydantic dumps). | Anything parsing error strings. |

## 7. How older clients keep working

**Protocol eras.** The SDK serves both from one endpoint and one stdio process (P-1), so no flag or second deployment.

| Client | Behaviour | Test |
|---|---|---|
| Modern (2026-07-28), HTTP or stdio | Stateless; optional `server/discover`; `ttlMs` cacheable lists | S6 |
| Legacy (`initialize`; 2025-06-18 verified, 2025-11-25 and 2025-03-26 to be tested) | `stateless_http=True`: no session ids, nothing to lose on restart; GET/DELETE get 405 | S6 (iterates every version the SDK lists) |
| Legacy client sending `Mcp-Session-Id`, `Last-Event-ID` | Ignored | S6 |
| HTTP+SSE (2024-11-05) | Not served (never was) | documented |
| Modern body, missing `MCP-Protocol-Version` header | Retested after `stateless_http` (P-9) | S6 |

**Tool names.** Because the 9 → 3 consolidation breaks existing prompts and configs:
- Release N keeps all 9 old names as **deprecated aliases** (`tools/legacy.py`). Each alias calls the new repository but returns the **old output shape** (snapshot-tested), has its description prefixed "DEPRECATED — use `<new tool>`", and logs `deprecated_tool_used name=…` so we know when removal is safe.
- Cost: 12 tools in the list during the window (more context per session). If you know there are no external consumers, say so and I drop S9 and the aliases (section 10, question 3).
- Release N+1 removes the aliases (S12) after the window you choose.

**Operational.** Unchanged env var names, plus the three new ones above. `.env.example` and `render.yaml` updated in S11.

## 8. Build order

Each step is small, ends green, and is one reviewable change. "Test" is what proves the step; no new test dependency (stdlib `unittest`, as today; integration tests opt in with `RUN_INTEGRATION=1`).

| Step | Work | Test / exit criterion | Closes |
|---|---|---|---|
| **G0** (you) | Run `supabase_readonly_role.sql`; switch `DATABASE_URL`; rotate owner password if exposed | S4's privilege test passes | S-1 |
| **S0** | Branch `rebuild`; commit the current working tree as a baseline (needs your OK, see section 10); add contract snapshot of today's 9 tools (`tools/list` JSON + sample outputs from a fake DB) | Snapshot test green on the baseline | safety net |
| **S1** | Packaging: one dependency list in `pyproject.toml` (declare `starlette`, `pydantic`), `uv.lock`, `.python-version`; dict annotations (drop `mcp.types` import) | Fresh-clone `uv sync --locked`; `pip check` clean; importing the package under `-W error` raises no warnings; snapshot unchanged | M-3, P-7 |
| **S2** | Move code into `asset_accounting_mcp/` per section 4; no behaviour change | The existing 23 tests pass with only import paths edited; snapshot unchanged | structure |
| **S3** | `config.py` validation (DB URL scheme, SSL mode, token length, host default) and `errors.py` taxonomy | Regression tests for R-5 to R-9: each bad config exits with one readable line; errors reaching clients contain no hostnames, SQL or tracebacks | M-4, L-4 |
| **S4** | DB layer: connect/pool/statement timeouts, read-only set once rather than per call, count via `COUNT(*) OVER()`, `verify-full` option | Unit: statements per call asserted. Blackhole test (R-4) fails fast with `DatabaseUnavailable`. **Integration:** role privileges (no write, no other relations), totals equal 996/909/87 and the three known sums, 10 parallel calls within budget. **Latency goal:** measured against today's 1.5–4.7 s; target is stated after S4's first measurement, not before | S-1 verified, H-3, H-4 |
| **S5** | HTTP hardening: fail-closed auth via `TokenVerifier`, Origin/Host protection, `stateless_http` + `json_response`, 405s, `/ready` policy, rate limit + concurrency cap | Security regression tests for R-10 to R-15: non-ASCII header gives 401; no token configured means startup refuses; Origin 403 / Host 421; no `Mcp-Session-Id` ever issued; 20 concurrent `/health` calls do not slow tool calls (inverse of R-12); over-limit calls rejected | H-1, H-2, M-1, M-2, S-2, L-5 |
| **S6** | Protocol conformance suite from the probe scripts, both eras, HTTP and stdio; `tools/list` snapshot; honest capabilities; `cache_ttl` | Asserts: `server/discover` fields; `ttlMs>0`; deterministic order across calls; `-32020`/`-32022` shapes; legacy `initialize` for every SDK-listed version; stdout contains only JSON-RPC (R-2 as a permanent test); `listChanged`/`subscribe` false | P-1 to P-10 |
| **S7** | `models.py` + `repository.py` + `get_portfolio_summary` | Unit: SQL builders cannot receive free text in `ORDER BY`/`GROUP BY` (allowlist test for every enum value). Fake-repository golden outputs. Integration: grouped totals sum to overall totals | L-3 |
| **S8** | `search_assets` v2 and `get_asset` | Unit: LIKE escaping, sort allowlist, bounds, exactly-one-identifier rule, hints on empty results, concise ⊂ detailed with identical names. Integration: `search_assets(sort_by=net_book_value, sort_order=desc, limit=5)` equals the old `get_top_assets` result; concise size ≤ target | M-7, L-2 |
| **S9** | `tools/legacy.py` aliases | Each old tool's output equals the S0 snapshot byte for byte; description carries the DEPRECATED prefix; usage log emitted | compatibility |
| **S10** | Descriptions, resource and prompt pass; **tool-use eval** (about 12 realistic tasks with verifiable answers, e.g. "total net book value of Retired assets in cost center X") run old toolset vs new | Metrics: accuracy, tool calls, tokens, tool errors. Exit: new ≥ old on accuracy with fewer calls/tokens. **Needs an Anthropic API key and spend; skippable (section 10, question 6)**, in which case the same tasks run as scripted call sequences | Anthropic guidance |
| **S11** | `render.yaml` (pinned Python, `HOST`, `ALLOWED_HOSTS`, token generated), README rewrite (every claim backed by a test or probe), delete `test_db.py`, move `smoke_test.py` | Fresh-clone script: `uv sync --locked && python -m unittest && stdio handshake`. Real Render deploy checked manually (**UNVERIFIED** until done) | L-1, L-7, L-8, docs |
| **S12** (later release) | Remove aliases after the agreed window | Snapshot updated deliberately; release notes list every removed name | finishes the breaking change |

Order logic: G0 and S0–S2 make the ground safe; S3–S5 fix the findings that hurt now (security, hangs) before any tool is redesigned; S6 locks protocol behaviour; S7–S9 are the redesign, with the old contract still pinned; S10–S12 verify and ship.

## 9. Out of scope (deliberately)

Tasks extension (queries finish in seconds); MRTR/elicitation (no server-initiated questions); `subscriptions/listen` and `listChanged` (the tool set is static); Roots/Sampling/MCP Logging (deprecated); MCP Apps (`ui` extension); `x-mcp-header` (no parameter needs network routing); OAuth (Phase 2); multi-tenant access control; write tools.

## 10. Approval needed, plus remaining UNVERIFIED items

**Questions (the answer changes what I build):**

1. **G0:** will you run the role SQL and switch the credential? Is the same owner credential also set on Render?
2. **Clients:** which clients will connect to the remote server (Claude Code, Cursor, Antigravity, claude.ai web)? Any that cannot send a custom `Authorization` header decide whether OAuth Phase 2 is needed.
3. **Aliases:** are there consumers of the 9 old tool names beyond you? If none, I skip S9/S12 and the breaking change lands in one release. If some, how long a window?
4. **Python:** which version should Render run? (I verified only 3.14.4.)
5. **S0:** may I create a branch and commit the existing uncommitted working tree as the baseline? (Not done yet; it writes to git.)
6. **S10:** is an Anthropic API key and the spend for the eval acceptable, or script the tasks without a model?
7. **Concise columns:** is the proposed 11-column set right, or do you routinely need others (for example `description`, `valuation_view`)?

**UNVERIFIED (to be settled by the named step):**
- Turning off the advertised `listChanged`/`subscribe` (source comment points to `FASTMCP_ENABLE_SUBSCRIPTIONS_LISTEN`; not tested), and whether `logging` and `extensions.ui` can be suppressed. S6 asserts what is achievable and documents the rest.
- SDK `TokenVerifier` 401/challenge format and exemption of custom routes (S5).
- Read-only/`statement_timeout` set once per connection and `verify-full` TLS through the Supabase pooler (S4).
- Latency improvement (S4 measures; no number is promised).
- Legacy protocol versions other than 2025-06-18; missing-header handling under `stateless_http` (S6).
- Unknown-tool result shape (SDK deviation, P-8): test only.
- Render Python versions and spin-down behaviour (S11).
- Real-client behaviour for Claude, Cursor and Antigravity; none tested.
- Second half of the SDK `migration.md` (section 0).

**After approval** I will also append the new findings (S-2 Origin/Host, the P-5 capability issue, the P-4 correction to M-2) to `AUDIT.md`. I have not edited it.

**Stopping here until you approve, or tell me what to change.**
