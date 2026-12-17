"""Tool: assetacct_search_assets.

No ``from __future__ import annotations``: the annotations are built inside ``register`` (the ``limit`` maximum
comes from configuration) and the SDK derives the input schema from them.
"""

from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..schemas.models import NBV_AS_OF, AssetSearchResult, AssetStatus, ResponseFormat, SearchSort, SortOrder
from ..services.repository import AssetRepository
from ..utils.errors import AppError
from .common import MAX_BIGINT, MAX_OFFSET, READ_ONLY, forbid_unknown_arguments

NAME = "assetacct_search_assets"

DESCRIPTION = f"""Find fixed-asset records by free text, identifiers or filters, or rank them by a financial \
metric to get a top-N. Returns one page of matching records plus paging details.

Use when: you need to locate or list specific assets ("assets in cost center X", "the 5 highest by net book \
value", "records mentioning pump", "Retired assets"), or look one up by fixed_asset code or material number.
Do not use for: totals, counts or breakdowns across many records (use assetacct_get_portfolio_summary; it is \
exact and far cheaper than paging through records), or the full record of one asset whose id you already \
have (use assetacct_get_asset).

How it works: search_text is a case-insensitive substring match over asset, fixed_asset, asset_desc, \
description and material number (% and _ are matched literally). fixed_asset, material_number, status and \
cost_center are exact matches. All filters combine with AND. Default order is the source spreadsheet row; set \
sort_by to a metric to rank (largest first unless sort_order='asc'; records with no value always come last). \
Money values are exact decimal strings, there is no currency column, and net book value is as of {NBV_AS_OF}. \
response_format 'concise' (default) returns 11 key fields per record (omitting the longer `description` column, \
which `search_text` also searches); 'detailed' returns all 21 columns and is \
about three times larger, so use a small limit with it. Zero matches is not an error: you get an empty list and \
a hint. While has_more is true, call again with offset = next_offset."""


def register(server: MCPServer, repo: AssetRepository, *, max_results: int) -> None:
    default_limit = min(20, max_results)

    @server.tool(
        name=NAME,
        title="Search Assets",
        description=DESCRIPTION,
        annotations=READ_ONLY,
        structured_output=True,
    )
    async def search_assets(
        search_text: Annotated[
            str,
            Field(max_length=200, description="Case-insensitive text to find in asset, fixed_asset, asset_desc, description or material number. Empty for no text filter."),
        ] = "",
        fixed_asset: Annotated[
            str,
            Field(max_length=100, description="Exact fixed-asset code. Empty for no filter."),
        ] = "",
        material_number: Annotated[
            int | None,
            Field(ge=0, le=MAX_BIGINT, description="Exact material number. Omit for no filter."),
        ] = None,
        status: Annotated[
            AssetStatus | None,
            Field(description="Only records with this lifecycle status. Omit for all."),
        ] = None,
        cost_center: Annotated[
            str,
            Field(max_length=100, description="Exact cost center. Empty for no filter; list valid values with assetacct_get_portfolio_summary group_by='cost_center'."),
        ] = "",
        sort_by: Annotated[
            SearchSort,
            Field(description="Order by 'source_row' (original spreadsheet order) or by a metric to rank records."),
        ] = "source_row",
        sort_order: Annotated[
            SortOrder | None,
            Field(description="'asc' or 'desc'. Omit for the natural order: ascending for source_row, descending for metrics."),
        ] = None,
        limit: Annotated[
            int,
            Field(ge=1, le=max_results, description=f"Records per page (1-{max_results})."),
        ] = default_limit,
        offset: Annotated[
            int,
            Field(ge=0, le=MAX_OFFSET, description="Zero-based index of the first record to return. Use next_offset from the previous page."),
        ] = 0,
        response_format: Annotated[
            ResponseFormat,
            Field(description="'concise' for 11 key fields per record, 'detailed' for all 21 columns."),
        ] = "concise",
    ) -> AssetSearchResult:
        try:
            return await repo.search_assets(
                search_text=search_text.strip() or None,
                fixed_asset=fixed_asset.strip() or None,
                material_number=material_number,
                status=status,
                cost_center=cost_center.strip() or None,
                sort_by=sort_by,
                sort_order=sort_order,
                limit=limit,
                offset=offset,
                response_format=response_format,
            )
        except AppError as exc:
            raise ToolError(exc.user_message) from exc

    forbid_unknown_arguments(server, NAME)
