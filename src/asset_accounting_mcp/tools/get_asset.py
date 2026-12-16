"""Tool: assetacct_get_asset.

No ``from __future__ import annotations``: the SDK derives the input schema from the real annotations.
"""

from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..services.repository import AssetRepository
from ..utils.errors import AppError
from ..schemas.models import NBV_AS_OF, AssetLookup
from .common import MAX_BIGINT, MAX_INT4, READ_ONLY, forbid_unknown_arguments

NAME = "assetacct_get_asset"

DESCRIPTION = f"""Return the complete record (all 21 columns) of one fixed asset, identified either by its \
database id or by its original spreadsheet row number (source_excel_row). Give exactly one of the two.

Use when: you already have an id or source_excel_row (for example from assetacct_search_assets results) and \
need every field of that record.
Do not use for: finding assets by name, code, cost center, status or amount (use assetacct_search_assets), or \
totals and breakdowns (use assetacct_get_portfolio_summary).

Notes: an identifier that matches nothing is not an error; you get found=false and a hint. Money values are \
exact decimal strings, there is no currency column, and net book value is as of {NBV_AS_OF}."""


def register(server: MCPServer, repo: AssetRepository) -> None:
    @server.tool(
        name=NAME,
        title="Get Asset",
        description=DESCRIPTION,
        annotations=READ_ONLY,
        structured_output=True,
    )
    async def get_asset(
        id: Annotated[  # noqa: A002 - the public parameter name is part of the tool contract
            int | None,
            Field(ge=1, le=MAX_BIGINT, description="Database id of the asset (the `id` field in search results). Omit if you pass excel_row."),
        ] = None,
        excel_row: Annotated[
            int | None,
            Field(ge=1, le=MAX_INT4, description="Row number in the original spreadsheet (the `source_excel_row` field in search results). Omit if you pass id."),
        ] = None,
    ) -> AssetLookup:
        try:
            return await repo.get_asset(id=id, excel_row=excel_row)
        except AppError as exc:
            raise ToolError(exc.user_message) from exc

    forbid_unknown_arguments(server, NAME)
