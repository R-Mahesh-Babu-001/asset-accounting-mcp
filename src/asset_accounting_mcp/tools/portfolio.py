"""Tool: get_portfolio_summary.

Deliberately has no ``from __future__ import annotations``: the parameter annotations below are built inside
``register`` (the ``limit`` maximum comes from configuration) and the SDK derives the input schema from them.
"""

from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..schemas.models import NBV_AS_OF, AssetStatus, GroupBy, GroupSort, PortfolioSummary
from ..services.repository import AssetRepository
from ..utils.errors import AppError
from .common import MAX_OFFSET, READ_ONLY, forbid_unknown_arguments

NAME = "assetacct_get_portfolio_summary"

DESCRIPTION = f"""Summarize the fixed-asset register: how many asset records there are and their total \
historical cost, salvage value and net book value (NBV), for the whole register or one slice, optionally \
broken down by lifecycle status or by cost center.

Use when: you need totals, counts or a breakdown ("how many assets are Retired?", "net book value by cost \
center"), or you need the list of valid cost_center values to use as a filter (call with group_by='cost_center').
Do not use for: listing or finding individual assets (use assetacct_search_assets) or reading one asset's \
full record (use assetacct_get_asset); this tool returns aggregates only.

Notes: money values are exact decimal strings and the data has no currency column. NBV is as of {NBV_AS_OF}. \
A sum over zero matching records is null, not 0. Lifecycle status is 'Capitalized' or 'Retired'. An unknown \
cost_center is not an error: you get zero totals and a hint listing the valid cost centers. Breakdown rows are \
paginated: while pagination.has_more is true, call again with offset = offset + count."""


def register(server: MCPServer, repo: AssetRepository, *, max_results: int) -> None:
    default_limit = min(100, max_results)

    @server.tool(
        name=NAME,
        title="Get Portfolio Summary",
        description=DESCRIPTION,
        annotations=READ_ONLY,
        structured_output=True,
    )
    async def get_portfolio_summary(
        group_by: Annotated[
            GroupBy,
            Field(description="'none' for overall totals only; 'status' or 'cost_center' to add a per-group breakdown."),
        ] = "none",
        status: Annotated[
            AssetStatus | None,
            Field(description="Only count assets with this lifecycle status. Omit for all."),
        ] = None,
        cost_center: Annotated[
            str,
            Field(max_length=100, description="Only count assets in this exact cost center. Empty for all."),
        ] = "",
        sort_by: Annotated[
            GroupSort,
            Field(description="Order of the breakdown rows. Metrics sort highest first; 'cost_center' sorts by name."),
        ] = "cost_center",
        limit: Annotated[
            int,
            Field(ge=1, le=max_results, description=f"Breakdown rows per page (1-{max_results})."),
        ] = default_limit,
        offset: Annotated[
            int,
            Field(ge=0, le=MAX_OFFSET, description="Zero-based offset of the first breakdown row to return."),
        ] = 0,
    ) -> PortfolioSummary:
        try:
            return await repo.portfolio_summary(
                group_by=group_by,
                status=status,
                cost_center=cost_center.strip() or None,
                sort_by=sort_by,
                limit=limit,
                offset=offset,
            )
        except AppError as exc:
            # The SDK shows the model only a ToolError's message; anything else becomes a generic failure.
            raise ToolError(exc.user_message) from exc

    forbid_unknown_arguments(server, NAME)
