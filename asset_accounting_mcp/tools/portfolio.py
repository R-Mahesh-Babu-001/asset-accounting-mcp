"""Tool: get_portfolio_summary.

Deliberately has no ``from __future__ import annotations``: the parameter annotations below are built inside
``register`` (the ``limit`` maximum comes from configuration) and the SDK derives the input schema from them.
"""

from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from ..db.repository import AssetRepository
from ..errors import AppError
from ..models import NBV_AS_OF, AssetStatus, GroupBy, GroupSort, PortfolioSummary

READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

DESCRIPTION = f"""Summarize the fixed-asset register: how many asset records there are and their total \
historical cost, salvage value and net book value (NBV), for everything or for a filtered slice, \
optionally broken down by lifecycle status or by cost center.

Use this first to see the shape of the data. Call it with group_by='cost_center' to discover the valid \
cost_center values you can pass as a filter here or to other tools.

Notes: money values are exact decimal strings (the data has no currency column). NBV is as of {NBV_AS_OF}. \
A sum over zero matching records is null, not 0. Lifecycle status is 'Capitalized' or 'Retired'. \
Grouped results are paginated; pass offset = offset + count to get the next page while has_more is true."""


def register(server: MCPServer, repo: AssetRepository, *, max_results: int) -> None:
    default_limit = min(100, max_results)

    @server.tool(
        name="get_portfolio_summary",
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
            Field(ge=0, description="Zero-based offset of the first breakdown row to return."),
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
