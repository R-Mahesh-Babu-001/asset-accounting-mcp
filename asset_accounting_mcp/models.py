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
