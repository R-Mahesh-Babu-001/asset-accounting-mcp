
import os
import secrets
from decimal import Decimal

import uvicorn
from fastmcp import FastMCP
from sqlalchemy import text
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from database import execute_query


mcp = FastMCP("Asset Accounting MCP")


class BearerAuthMiddleware(BaseHTTPMiddleware):
    """Require Authorization: Bearer <MCP_AUTH_TOKEN> for all non-health routes when configured."""

    def __init__(self, app, token: str):
        super().__init__(app)
        self.token = token

    async def dispatch(self, request: Request, call_next):
        if request.url.path == "/health":
            return await call_next(request)

        auth_header = request.headers.get("authorization", "")
        expected = f"Bearer {self.token}"
        if not secrets.compare_digest(auth_header, expected):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)

        return await call_next(request)


@mcp.custom_route("/health", methods=["GET"])
async def health_check(request: Request) -> JSONResponse:
    """Return a lightweight HTTP health check response."""
    return JSONResponse({"status": "ok", "service": "asset-accounting-mcp"})


def serialize_rows(rows):
    """Convert database values into JSON-friendly values."""

    output = []

    for row in rows:
        item = dict(row)

        for key, value in item.items():
            if isinstance(value, Decimal):
                item[key] = str(value)

        output.append(item)

    return output


@mcp.tool
async def get_asset_summary() -> dict:
    """
    Get the overall financial summary of all assets.

    Returns record count, historical cost, salvage value
    and net book value.
    """

    query = """
        SELECT
            COUNT(*) AS total_records,
            SUM(historical_cost) AS total_historical_cost,
            SUM(salvage_value) AS total_salvage_value,
            SUM(nbv_on_2023_01_31) AS total_net_book_value
        FROM public.asset_accounting_records
    """

    rows = await execute_query(query)

    return serialize_rows(rows)[0]


@mcp.tool
async def get_asset_status_summary() -> list:
    """
    Get asset counts grouped by lifecycle status.
    """

    query = """
        SELECT
            fixed_asset_life_cycle_status AS status,
            COUNT(*) AS total_assets,
            SUM(historical_cost) AS historical_cost,
            SUM(nbv_on_2023_01_31) AS net_book_value
        FROM public.asset_accounting_records
        GROUP BY fixed_asset_life_cycle_status
        ORDER BY status
    """

    rows = await execute_query(query)

    return serialize_rows(rows)


@mcp.tool
async def search_assets(
    search_text: str = "",
    status: str = "",
    cost_center: str = "",
    limit: int = 20,
    offset: int = 0,
) -> list:
    """
    Search asset records using optional filters.

    search_text searches asset number, description and material.
    status can be Capitalized or Retired.
    cost_center filters by exact cost center.
    limit is restricted to 100 records.
    """

    if status and status not in ["Capitalized", "Retired"]:
        raise ValueError("Invalid asset status")

    limit = max(1, min(limit, 100))
    offset = max(0, offset)

    conditions = []
    params = {
        "limit": limit,
        "offset": offset,
    }

    if search_text.strip():
        conditions.append("""
            (
                asset ILIKE :search
                OR fixed_asset ILIKE :search
                OR asset_desc ILIKE :search
                OR description ILIKE :search
                OR CAST(individual_material AS TEXT) ILIKE :search
            )
        """)
        params["search"] = f"%{search_text.strip()}%"

    if status:
        conditions.append(
            "fixed_asset_life_cycle_status = :status"
        )
        params["status"] = status

    if cost_center:
        conditions.append(
            "cost_center = :cost_center"
        )
        params["cost_center"] = cost_center

    where_clause = ""

    if conditions:
        where_clause = "WHERE " + " AND ".join(conditions)

    query = f"""
        SELECT *
        FROM public.asset_accounting_records
        {where_clause}
        ORDER BY source_excel_row
        LIMIT :limit
        OFFSET :offset
    """

    rows = await execute_query(query, params)

    return serialize_rows(rows)


@mcp.tool
async def get_asset_by_id(asset_id: int) -> list:
    """
    Retrieve an asset using its generated database primary key.
    """

    query = """
        SELECT *
        FROM public.asset_accounting_records
        WHERE id = :asset_id
        LIMIT 1
    """

    rows = await execute_query(
        query,
        {"asset_id": asset_id}
    )

    return serialize_rows(rows)


@mcp.tool
async def get_asset_by_fixed_asset(
    fixed_asset: str
) -> list:
    """
    Find asset records using their Fixed Asset number.

    Multiple matching records may be returned.
    """

    query = """
        SELECT *
        FROM public.asset_accounting_records
        WHERE fixed_asset = :fixed_asset
        ORDER BY source_excel_row
        LIMIT 100
    """

    rows = await execute_query(
        query,
        {"fixed_asset": fixed_asset}
    )

    return serialize_rows(rows)


@mcp.tool
async def get_asset_by_material(
    material_number: int
) -> list:
    """
    Find assets using Individual Material number.

    Multiple matching records may be returned.
    """

    query = """
        SELECT *
        FROM public.asset_accounting_records
        WHERE individual_material = :material_number
        ORDER BY source_excel_row
        LIMIT 100
    """

    rows = await execute_query(
        query,
        {"material_number": material_number}
    )

    return serialize_rows(rows)


@mcp.tool
async def get_asset_by_excel_row(
    excel_row: int
) -> list:
    """
    Retrieve an asset using its original Excel row number.
    """

    query = """
        SELECT *
        FROM public.asset_accounting_records
        WHERE source_excel_row = :excel_row
        LIMIT 1
    """

    rows = await execute_query(
        query,
        {"excel_row": excel_row}
    )

    return serialize_rows(rows)


@mcp.tool
async def list_cost_centers() -> list:
    """
    Return all distinct cost centers and their asset counts.
    """

    query = """
        SELECT
            cost_center,
            COUNT(*) AS total_assets
        FROM public.asset_accounting_records
        WHERE cost_center IS NOT NULL
        GROUP BY cost_center
        ORDER BY cost_center
        LIMIT 100
    """

    rows = await execute_query(query)

    return serialize_rows(rows)


def create_app():
    """Create the ASGI app with optional Bearer-token protection for deployment."""
    token = os.getenv("MCP_AUTH_TOKEN", "").strip()
    middleware = [Middleware(BearerAuthMiddleware, token=token)] if token else None
    return mcp.http_app(transport="http", middleware=middleware)


if __name__ == "__main__":
    app = create_app()
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000")),
    )
