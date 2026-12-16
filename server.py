"""Production-grade read-only FastMCP server for public.asset_accounting_records."""

from __future__ import annotations

import argparse
import logging
import sys
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

import uvicorn
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from auth import (
    BearerAuthMiddleware,
    EnforceHTTPSMiddleware,
    OriginValidationMiddleware,
    RateLimitMiddleware,
)
from config import Settings, TransportMode, is_loopback_host
from database import DatabaseError, check_database_connection, dispose_engine, execute_query
from serialization import escape_like, format_monetary, serialize_rows

SERVER_VERSION = "1.0.0"

settings = Settings.from_env()


def _configure_logging(level: str) -> None:
    """Configure structured logging to stderr (never stdout, which is reserved for stdio MCP)."""
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        stream=sys.stderr,
        force=True,
    )


_configure_logging(settings.log_level)
logger = logging.getLogger("asset_accounting_mcp.server")

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

AssetStatus = Literal["Capitalized", "Retired"]
CostCenterSort = Literal["cost_center", "total_assets", "historical_cost", "net_book_value"]
TopAssetMetric = Literal["historical_cost", "net_book_value", "salvage_value"]

COST_CENTER_SORT_CLAUSES: dict[CostCenterSort, str] = {
    "cost_center": "cost_center ASC",
    "total_assets": "total_assets DESC, cost_center ASC",
    "historical_cost": "total_historical_cost DESC NULLS LAST, cost_center ASC",
    "net_book_value": "total_net_book_value DESC NULLS LAST, cost_center ASC",
}

TOP_ASSET_METRIC_CLAUSES: dict[TopAssetMetric, str] = {
    "historical_cost": "historical_cost DESC NULLS LAST, source_excel_row ASC",
    "net_book_value": "nbv_on_2023_01_31 DESC NULLS LAST, source_excel_row ASC",
    "salvage_value": "salvage_value DESC NULLS LAST, source_excel_row ASC",
}

SERVER_INSTRUCTIONS = (
    "Read-only MCP server for querying fixed asset accounting records in "
    "`public.asset_accounting_records`. All monetary amounts (historical_cost, "
    "salvage_value, nbv_on_2023_01_31) are returned as decimal strings to preserve "
    "exact financial precision. Use `get_asset_summary` and `get_asset_status_summary` "
    "for portfolio totals, `list_cost_centers` for cost-center breakdowns, and "
    "`search_assets` (with `limit`/`offset` pagination) for filtered record retrieval."
)


@asynccontextmanager
async def app_lifespan(_server: FastMCP):
    """Ensure pooled database connections are cleanly disposed on server shutdown."""
    try:
        yield
    finally:
        await dispose_engine()


mcp = FastMCP(
    name=settings.mcp_server_name,
    version=SERVER_VERSION,
    instructions=SERVER_INSTRUCTIONS,
    mask_error_details=True,
    strict_input_validation=True,
    lifespan=app_lifespan,
)


async def _run_query(query: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Execute a query and convert DatabaseError into an MCP ToolError."""
    try:
        return await execute_query(query, params)
    except DatabaseError as exc:
        raise ToolError(str(exc)) from exc


def _clamp_limit(limit: int) -> int:
    return max(1, min(limit, settings.max_results))


def _paginated_response(
    items: list[dict[str, Any]],
    total_count: int,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    return {
        "items": items,
        "total_count": total_count,
        "count": len(items),
        "limit": limit,
        "offset": offset,
        "has_more": (offset + len(items)) < total_count,
    }


@mcp.custom_route("/health", methods=["GET"])
async def health_check(_request: Request) -> JSONResponse:
    """Lightweight liveness probe for container orchestrators."""
    return JSONResponse(
        {
            "status": "ok",
            "service": settings.mcp_server_name,
            "version": SERVER_VERSION,
        }
    )


@mcp.custom_route("/ready", methods=["GET"])
async def readiness_check(_request: Request) -> JSONResponse:
    """Readiness probe verifying database connectivity."""
    try:
        total_records = await check_database_connection()
    except DatabaseError as exc:
        return JSONResponse(
            {"status": "unavailable", "error": str(exc)},
            status_code=503,
        )
    return JSONResponse(
        {
            "status": "ready",
            "service": settings.mcp_server_name,
            "total_records": total_records,
        }
    )


@mcp.tool(
    title="Get Asset Portfolio Summary",
    tags={"summary", "finance"},
    annotations=READ_ONLY_ANNOTATIONS,
)
async def get_asset_summary() -> dict[str, Any]:
    """Get the overall financial and count summary of all asset accounting records.

    Returns total, capitalized, and retired record counts along with total
    historical cost, salvage value, and net book value as exact decimal strings.
    """
    query = """
        SELECT
            COUNT(*) AS total_records,
            COUNT(*) FILTER (WHERE fixed_asset_life_cycle_status = 'Capitalized') AS capitalized_records,
            COUNT(*) FILTER (WHERE fixed_asset_life_cycle_status = 'Retired') AS retired_records,
            SUM(historical_cost) AS total_historical_cost,
            SUM(salvage_value) AS total_salvage_value,
            SUM(nbv_on_2023_01_31) AS total_net_book_value
        FROM public.asset_accounting_records
    """
    rows = await _run_query(query)
    row = rows[0] if rows else {}
    return {
        "total_records": int(row.get("total_records") or 0),
        "capitalized_records": int(row.get("capitalized_records") or 0),
        "retired_records": int(row.get("retired_records") or 0),
        "total_historical_cost": format_monetary(row.get("total_historical_cost")),
        "total_salvage_value": format_monetary(row.get("total_salvage_value")),
        "total_net_book_value": format_monetary(row.get("total_net_book_value")),
    }


@mcp.tool(
    title="Get Asset Status Summary",
    tags={"summary", "status"},
    annotations=READ_ONLY_ANNOTATIONS,
)
async def get_asset_status_summary() -> list[dict[str, Any]]:
    """Get asset counts and financial totals grouped by lifecycle status."""
    query = """
        SELECT
            fixed_asset_life_cycle_status AS status,
            COUNT(*) AS total_assets,
            SUM(historical_cost) AS historical_cost,
            SUM(salvage_value) AS salvage_value,
            SUM(nbv_on_2023_01_31) AS net_book_value
        FROM public.asset_accounting_records
        GROUP BY fixed_asset_life_cycle_status
        ORDER BY status
    """
    rows = await _run_query(query)
    return [
        {
            "status": row.get("status"),
            "total_assets": int(row.get("total_assets") or 0),
            "historical_cost": format_monetary(row.get("historical_cost")),
            "salvage_value": format_monetary(row.get("salvage_value")),
            "net_book_value": format_monetary(row.get("net_book_value")),
        }
        for row in rows
    ]


@mcp.tool(
    title="Search Asset Records",
    tags={"search", "assets"},
    annotations=READ_ONLY_ANNOTATIONS,
)
async def search_assets(
    search_text: Annotated[
        str,
        Field(
            default="",
            max_length=200,
            description="Optional case-insensitive substring match across asset, fixed_asset, descriptions, and individual_material.",
        ),
    ] = "",
    status: Annotated[
        AssetStatus | None,
        Field(
            default=None,
            description="Optional lifecycle status filter: 'Capitalized' or 'Retired'.",
        ),
    ] = None,
    cost_center: Annotated[
        str,
        Field(
            default="",
            max_length=100,
            description="Optional exact cost center filter.",
        ),
    ] = "",
    limit: Annotated[
        int,
        Field(
            default=20,
            ge=1,
            le=500,
            description="Maximum records per page (clamped to server MAX_RESULTS, default 100).",
        ),
    ] = 20,
    offset: Annotated[
        int,
        Field(
            default=0,
            ge=0,
            description="Zero-based pagination offset.",
        ),
    ] = 0,
) -> dict[str, Any]:
    """Search asset records with optional text, lifecycle status, and cost-center filters.

    Returns a paginated envelope with `items`, `total_count`, `count`, `limit`, `offset`, and `has_more`.
    """
    effective_limit = _clamp_limit(limit)
    conditions: list[str] = []
    params: dict[str, Any] = {
        "limit": effective_limit,
        "offset": offset,
    }

    cleaned_search = search_text.strip()
    if cleaned_search:
        conditions.append(
            r"""
            (
                asset ILIKE :search ESCAPE '\'
                OR fixed_asset ILIKE :search ESCAPE '\'
                OR asset_desc ILIKE :search ESCAPE '\'
                OR description ILIKE :search ESCAPE '\'
                OR CAST(individual_material AS TEXT) ILIKE :search ESCAPE '\'
            )
            """
        )
        params["search"] = f"%{escape_like(cleaned_search)}%"

    if status is not None:
        conditions.append("fixed_asset_life_cycle_status = :status")
        params["status"] = status

    cleaned_cost_center = cost_center.strip()
    if cleaned_cost_center:
        conditions.append("cost_center = :cost_center")
        params["cost_center"] = cleaned_cost_center

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    count_query = f"""
        SELECT COUNT(*) AS total_count
        FROM public.asset_accounting_records
        {where_clause}
    """
    data_query = f"""
        SELECT *
        FROM public.asset_accounting_records
        {where_clause}
        ORDER BY source_excel_row
        LIMIT :limit
        OFFSET :offset
    """

    count_rows = await _run_query(count_query, params)
    total_count = int(count_rows[0]["total_count"]) if count_rows else 0
    rows = await _run_query(data_query, params) if total_count > 0 else []

    return _paginated_response(serialize_rows(rows), total_count, effective_limit, offset)


@mcp.tool(
    title="Get Asset By ID",
    tags={"lookup", "assets"},
    annotations=READ_ONLY_ANNOTATIONS,
)
async def get_asset_by_id(
    asset_id: Annotated[int, Field(ge=1, description="Database-generated primary key `id`.")],
) -> dict[str, Any]:
    """Retrieve a single asset record by its database-generated primary key `id`."""
    query = """
        SELECT *
        FROM public.asset_accounting_records
        WHERE id = :asset_id
        LIMIT 1
    """
    rows = await _run_query(query, {"asset_id": asset_id})
    serialized = serialize_rows(rows)
    if not serialized:
        return {"found": False, "asset": None}
    return {"found": True, "asset": serialized[0]}


@mcp.tool(
    title="Get Assets By Fixed Asset Number",
    tags={"lookup", "assets"},
    annotations=READ_ONLY_ANNOTATIONS,
)
async def get_asset_by_fixed_asset(
    fixed_asset: Annotated[
        str,
        Field(min_length=1, max_length=100, description="Exact Fixed Asset number."),
    ],
    limit: Annotated[int, Field(ge=1, le=500, description="Maximum records per page.")] = 100,
    offset: Annotated[int, Field(ge=0, description="Zero-based pagination offset.")] = 0,
) -> dict[str, Any]:
    """Find asset records matching an exact Fixed Asset number (paginated)."""
    cleaned = fixed_asset.strip()
    if not cleaned:
        raise ToolError("fixed_asset must not be empty.")

    effective_limit = _clamp_limit(limit)
    params = {"fixed_asset": cleaned, "limit": effective_limit, "offset": offset}

    count_rows = await _run_query(
        """
        SELECT COUNT(*) AS total_count
        FROM public.asset_accounting_records
        WHERE fixed_asset = :fixed_asset
        """,
        params,
    )
    total_count = int(count_rows[0]["total_count"]) if count_rows else 0
    rows = (
        await _run_query(
            """
            SELECT *
            FROM public.asset_accounting_records
            WHERE fixed_asset = :fixed_asset
            ORDER BY source_excel_row
            LIMIT :limit
            OFFSET :offset
            """,
            params,
        )
        if total_count > 0
        else []
    )
    return _paginated_response(serialize_rows(rows), total_count, effective_limit, offset)


@mcp.tool(
    title="Get Assets By Individual Material",
    tags={"lookup", "assets"},
    annotations=READ_ONLY_ANNOTATIONS,
)
async def get_asset_by_material(
    material_number: Annotated[int, Field(ge=0, description="Individual Material number.")],
    limit: Annotated[int, Field(ge=1, le=500, description="Maximum records per page.")] = 100,
    offset: Annotated[int, Field(ge=0, description="Zero-based pagination offset.")] = 0,
) -> dict[str, Any]:
    """Find asset records matching an Individual Material number (paginated)."""
    effective_limit = _clamp_limit(limit)
    params = {"material_number": material_number, "limit": effective_limit, "offset": offset}

    count_rows = await _run_query(
        """
        SELECT COUNT(*) AS total_count
        FROM public.asset_accounting_records
        WHERE individual_material = :material_number
        """,
        params,
    )
    total_count = int(count_rows[0]["total_count"]) if count_rows else 0
    rows = (
        await _run_query(
            """
            SELECT *
            FROM public.asset_accounting_records
            WHERE individual_material = :material_number
            ORDER BY source_excel_row
            LIMIT :limit
            OFFSET :offset
            """,
            params,
        )
        if total_count > 0
        else []
    )
    return _paginated_response(serialize_rows(rows), total_count, effective_limit, offset)


@mcp.tool(
    title="Get Asset By Excel Row",
    tags={"lookup", "assets"},
    annotations=READ_ONLY_ANNOTATIONS,
)
async def get_asset_by_excel_row(
    excel_row: Annotated[int, Field(ge=1, description="Original 1-based Excel row number.")],
) -> dict[str, Any]:
    """Retrieve a single asset record using its original `source_excel_row` number."""
    query = """
        SELECT *
        FROM public.asset_accounting_records
        WHERE source_excel_row = :excel_row
        LIMIT 1
    """
    rows = await _run_query(query, {"excel_row": excel_row})
    serialized = serialize_rows(rows)
    if not serialized:
        return {"found": False, "asset": None}
    return {"found": True, "asset": serialized[0]}


@mcp.tool(
    title="List Cost Centers",
    tags={"summary", "cost-centers"},
    annotations=READ_ONLY_ANNOTATIONS,
)
async def list_cost_centers(
    limit: Annotated[int, Field(ge=1, le=500, description="Maximum cost centers per page.")] = 100,
    offset: Annotated[int, Field(ge=0, description="Zero-based pagination offset.")] = 0,
    sort_by: Annotated[
        CostCenterSort,
        Field(
            default="cost_center",
            description="Sort order: 'cost_center', 'total_assets', 'historical_cost', or 'net_book_value'.",
        ),
    ] = "cost_center",
) -> dict[str, Any]:
    """Return distinct cost centers with asset counts and financial totals (paginated)."""
    effective_limit = _clamp_limit(limit)
    order_clause = COST_CENTER_SORT_CLAUSES[sort_by]
    params = {"limit": effective_limit, "offset": offset}

    count_rows = await _run_query(
        """
        SELECT COUNT(DISTINCT cost_center) AS total_count
        FROM public.asset_accounting_records
        WHERE cost_center IS NOT NULL
        """
    )
    total_count = int(count_rows[0]["total_count"]) if count_rows else 0

    rows = (
        await _run_query(
            f"""
            SELECT
                cost_center,
                COUNT(*) AS total_assets,
                SUM(historical_cost) AS total_historical_cost,
                SUM(salvage_value) AS total_salvage_value,
                SUM(nbv_on_2023_01_31) AS total_net_book_value
            FROM public.asset_accounting_records
            WHERE cost_center IS NOT NULL
            GROUP BY cost_center
            ORDER BY {order_clause}
            LIMIT :limit
            OFFSET :offset
            """,
            params,
        )
        if total_count > 0
        else []
    )

    items = [
        {
            "cost_center": row["cost_center"],
            "total_assets": int(row.get("total_assets") or 0),
            "total_historical_cost": format_monetary(row.get("total_historical_cost")),
            "total_salvage_value": format_monetary(row.get("total_salvage_value")),
            "total_net_book_value": format_monetary(row.get("total_net_book_value")),
        }
        for row in rows
    ]
    return _paginated_response(items, total_count, effective_limit, offset)


@mcp.tool(
    title="Get Top Assets By Financial Metric",
    tags={"analytics", "finance"},
    annotations=READ_ONLY_ANNOTATIONS,
)
async def get_top_assets(
    metric: Annotated[
        TopAssetMetric,
        Field(
            default="net_book_value",
            description="Financial metric to rank by: 'historical_cost', 'net_book_value', or 'salvage_value'.",
        ),
    ] = "net_book_value",
    status: Annotated[
        AssetStatus | None,
        Field(
            default=None,
            description="Optional lifecycle status filter: 'Capitalized' or 'Retired'.",
        ),
    ] = None,
    cost_center: Annotated[
        str,
        Field(
            default="",
            max_length=100,
            description="Optional exact cost center filter.",
        ),
    ] = "",
    limit: Annotated[
        int,
        Field(
            default=10,
            ge=1,
            le=50,
            description="Number of top assets to return (1-50).",
        ),
    ] = 10,
) -> list[dict[str, Any]]:
    """Return the highest-value asset records ranked by a financial metric."""
    effective_limit = min(limit, 50, settings.max_results)
    order_clause = TOP_ASSET_METRIC_CLAUSES[metric]
    conditions: list[str] = []
    params: dict[str, Any] = {"limit": effective_limit}

    if status is not None:
        conditions.append("fixed_asset_life_cycle_status = :status")
        params["status"] = status

    cleaned_cost_center = cost_center.strip()
    if cleaned_cost_center:
        conditions.append("cost_center = :cost_center")
        params["cost_center"] = cleaned_cost_center

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    query = f"""
        SELECT *
        FROM public.asset_accounting_records
        {where_clause}
        ORDER BY {order_clause}
        LIMIT :limit
    """
    rows = await _run_query(query, params)
    return serialize_rows(rows)


@mcp.resource(
    "asset-accounting://schema",
    name="Asset Accounting Table Schema",
    description="Schema, financial conventions, and query guidelines for public.asset_accounting_records.",
    mime_type="text/markdown",
)
def get_schema_resource() -> str:
    """Document the asset_accounting_records schema and conventions for MCP clients."""
    return (
        "# public.asset_accounting_records\n\n"
        "Read-only fixed asset register.\n\n"
        "## Key Columns\n"
        "- `id`: Database-generated primary key (integer)\n"
        "- `source_excel_row`: Original 1-based Excel row number (integer)\n"
        "- `asset`: Asset identifier (text)\n"
        "- `fixed_asset`: Fixed Asset number (text; may match multiple rows)\n"
        "- `individual_material`: Individual Material number (integer/numeric)\n"
        "- `asset_desc` / `description`: Asset descriptions (text)\n"
        "- `fixed_asset_life_cycle_status`: `'Capitalized'` or `'Retired'`\n"
        "- `cost_center`: Cost center code (text)\n"
        "- `historical_cost`: Historical acquisition cost (numeric, returned as string)\n"
        "- `salvage_value`: Salvage value (numeric, returned as string)\n"
        "- `nbv_on_2023_01_31`: Net book value as of 2023-01-31 (numeric, returned as string)\n"
    )


@mcp.prompt(
    name="asset_portfolio_review",
    description="Structured fixed-asset portfolio audit using the server's read-only tools.",
)
def asset_portfolio_review_prompt(cost_center: str = "") -> str:
    """Generate a structured portfolio review prompt for an accounting analyst."""
    scope = f"focusing on cost center `{cost_center}`" if cost_center.strip() else "across all cost centers"
    return (
        f"Perform a read-only fixed asset accounting review {scope}:\n"
        "1. Call `get_asset_summary` and `get_asset_status_summary` to establish portfolio totals.\n"
        "2. Call `list_cost_centers` (sorted by `net_book_value`) to identify the largest cost centers.\n"
        "3. Call `get_top_assets` by `net_book_value` and `historical_cost` to highlight top exposures.\n"
        "4. Present all monetary amounts with exact precision as returned by the tools."
    )


def create_app():
    """Create the Starlette/FastMCP ASGI app for HTTP deployments (fail-closed)."""
    has_static = bool(settings.mcp_auth_token)
    has_jwt = bool(settings.mcp_auth_jwt_secret or settings.mcp_auth_jwks_url)
    if not has_static and not has_jwt:
        raise ValueError(
            "Refusing to start HTTP MCP server without authentication: "
            "set MCP_AUTH_TOKEN (>= 32 chars) or JWT settings (MCP_AUTH_JWT_SECRET / MCP_AUTH_JWKS_URL)."
        )

    middleware: list[Middleware] = [
        Middleware(RateLimitMiddleware, requests_per_minute=settings.rate_limit_rpm),
    ]
    if settings.require_https:
        middleware.append(Middleware(EnforceHTTPSMiddleware))
    middleware.append(
        Middleware(
            OriginValidationMiddleware,
            allowed_origins=settings.allowed_origins,
            allow_loopback_origins=is_loopback_host(settings.host),
        )
    )
    middleware.append(
        Middleware(
            BearerAuthMiddleware,
            token=settings.mcp_auth_token,
            jwt_secret=settings.mcp_auth_jwt_secret,
            jwks_url=settings.mcp_auth_jwks_url,
            issuer=settings.mcp_auth_issuer,
            audience=settings.mcp_auth_audience,
        )
    )
    return mcp.http_app(transport="http", middleware=middleware, stateless_http=True)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Asset Accounting Read-Only MCP Server")
    parser.add_argument(
        "--transport",
        choices=("stdio", "http"),
        default=settings.mcp_transport,
        help="MCP transport mode (default: auto-detected from MCP_TRANSPORT or PORT).",
    )
    parser.add_argument("--host", default=settings.host, help="HTTP bind host (http transport only).")
    parser.add_argument("--port", type=int, default=settings.port, help="HTTP bind port (http transport only).")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    """Run the MCP server in stdio or HTTP mode."""
    args = _parse_args(argv)
    transport: TransportMode = args.transport

    if transport == "stdio":
        logger.info("Starting %s v%s over stdio", settings.mcp_server_name, SERVER_VERSION)
        mcp.run(transport="stdio", show_banner=False)
        return

    logger.info(
        "Starting %s v%s over HTTP on %s:%d",
        settings.mcp_server_name,
        SERVER_VERSION,
        args.host,
        args.port,
    )
    uvicorn.run(
        create_app(),
        host=args.host,
        port=args.port,
        log_level=settings.log_level.lower(),
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    main()
