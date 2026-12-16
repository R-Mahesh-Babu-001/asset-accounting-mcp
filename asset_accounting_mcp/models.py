"""Pydantic models: these define each tool's ``outputSchema``."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

AssetStatus = Literal["Capitalized", "Retired"]
GroupBy = Literal["none", "status", "cost_center"]
GroupSort = Literal["cost_center", "total_assets", "historical_cost", "net_book_value"]

NBV_AS_OF = "2023-01-31"


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Filters(_Out):
    status: AssetStatus | None = Field(description="Lifecycle status filter that was applied, if any.")
    cost_center: str | None = Field(description="Cost center filter that was applied, if any.")


class Totals(_Out):
    asset_count: int = Field(description="Number of asset records matching the filters.")
    capitalized_count: int = Field(description="Matching records with status 'Capitalized'.")
    retired_count: int = Field(description="Matching records with status 'Retired'.")
    historical_cost: str | None = Field(description="Sum of historical cost as an exact decimal string; null if nothing matched.")
    salvage_value: str | None = Field(description="Sum of salvage value as an exact decimal string; null if nothing matched.")
    net_book_value: str | None = Field(description=f"Sum of net book value as of {NBV_AS_OF}, exact decimal string; null if nothing matched.")


class Group(_Out):
    key: str | None = Field(description="The status or cost center this row summarizes.")
    asset_count: int
    historical_cost: str | None
    salvage_value: str | None
    net_book_value: str | None


class PageInfo(_Out):
    total_groups: int = Field(description="Number of groups across all pages.")
    count: int = Field(description="Number of groups in this page.")
    limit: int
    offset: int
    has_more: bool = Field(description="True if another page exists; request it with offset = offset + count.")


class PortfolioSummary(_Out):
    as_of_nbv: str = Field(description="Date the net book value figures are as of.")
    filters: Filters
    totals: Totals
    groups: list[Group] | None = Field(description="Breakdown rows when group_by is 'status' or 'cost_center'; otherwise null.")
    pagination: PageInfo | None = Field(description="Paging details for groups; null when group_by is 'none'.")
    hint: str | None = Field(description="Guidance when the result is empty or needs follow-up; otherwise null.")


# ---- search_assets / get_asset -------------------------------------------------------------------------------

SearchSort = Literal["source_row", "historical_cost", "net_book_value", "salvage_value"]
SortOrder = Literal["asc", "desc"]
ResponseFormat = Literal["concise", "detailed"]


class _AssetBase(_Out):
    """The columns present in every response format. Money columns are exact decimal strings (no currency)."""

    id: int = Field(description="Database primary key. Pass it as `id` to assetacct_get_asset.")
    source_excel_row: int = Field(description="Row number in the original spreadsheet. Unique per record.")
    asset: str | None = Field(description="Asset number.")
    fixed_asset: str | None = Field(description="Fixed-asset code.")
    asset_desc: str | None = Field(description="Short asset description.")
    individual_material: int | None = Field(description="Material number.")
    cost_center: str | None = Field(description="Cost center the asset belongs to.")
    fixed_asset_life_cycle_status: str | None = Field(description="Lifecycle status: 'Capitalized' or 'Retired'.")
    historical_cost: str | None = Field(description="Historical (acquisition) cost, exact decimal string; no currency.")
    salvage_value: str | None = Field(description="Salvage value, exact decimal string; no currency.")
    nbv_on_2023_01_31: str | None = Field(description=f"Net book value as of {NBV_AS_OF}, exact decimal string; no currency.")


class AssetConcise(_AssetBase):
    """Key fields only. Every name here also exists, with the same value, in the detailed format."""


class AssetDetailed(_AssetBase):
    """All 21 columns."""

    fixed_asset_class: int | None = Field(description="Fixed-asset class code.")
    created_on_excel_serial: int | None = Field(description="Creation date as an Excel serial date number.")
    valid_from_excel_serial: int | None = Field(description="Valid-from date as an Excel serial date number.")
    description: str | None = Field(description="Longer free-text description.")
    account_determination_group: str | None = Field(description="Account determination group.")
    created_on_text: str | None = Field(description="Creation date as text, as it appeared in the source.")
    valid_from_excel_serial_duplicate: int | None = Field(description="Second valid-from serial column from the source.")
    valid_to_text: str | None = Field(description="Valid-to date as text, as it appeared in the source.")
    valuation_view: str | None = Field(description="Valuation view code.")
    source_column_d: str | None = Field(description="Value of column D in the source spreadsheet (meaning undocumented).")


class AssetSearchResult(_Out):
    items: list[AssetDetailed] | list[AssetConcise] = Field(
        description="Matching records for this page; fields depend on response_format."
    )
    total_count: int = Field(description="Number of records matching the filters across all pages.")
    count: int = Field(description="Number of records in this page.")
    limit: int = Field(description="Page size that was applied.")
    offset: int = Field(description="Offset that was applied.")
    has_more: bool = Field(description="True if more records follow this page.")
    next_offset: int | None = Field(description="Offset to request for the next page; null on the last page.")
    response_format: ResponseFormat = Field(description="Format of the items.")
    hint: str | None = Field(description="Guidance when the page is empty; otherwise null.")


class AssetLookup(_Out):
    found: bool = Field(description="True if a record with that identifier exists.")
    asset: AssetDetailed | None = Field(description="The full record (all 21 columns); null when not found.")
    hint: str | None = Field(description="What to do next when nothing was found; otherwise null.")
