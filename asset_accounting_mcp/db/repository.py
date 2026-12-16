"""Typed queries over ``public.asset_accounting_records``.

All SQL is fixed text. Anything that varies is either a bound parameter (filters, limit, offset) or comes from
an allowlist keyed by an enum value (grouping column, ORDER BY clause); user text is never interpolated.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from ..models import (
    NBV_AS_OF,
    AssetStatus,
    Filters,
    Group,
    GroupBy,
    GroupSort,
    PageInfo,
    PortfolioSummary,
    Totals,
)
from ..serialization import format_money
from .client import ReadOnlyDatabase
from .guard import run_select
from .pagination import Page, fetch_page

TABLE = "public.asset_accounting_records"

_METRICS = (
    "COUNT(*) AS asset_count, "
    "SUM(historical_cost) AS historical_cost, "
    "SUM(salvage_value) AS salvage_value, "
    "SUM(nbv_on_2023_01_31) AS net_book_value"
)

_TOTALS_SQL = f"""
    SELECT
        COUNT(*) AS asset_count,
        COUNT(*) FILTER (WHERE fixed_asset_life_cycle_status = 'Capitalized') AS capitalized_count,
        COUNT(*) FILTER (WHERE fixed_asset_life_cycle_status = 'Retired') AS retired_count,
        SUM(historical_cost) AS historical_cost,
        SUM(salvage_value) AS salvage_value,
        SUM(nbv_on_2023_01_31) AS net_book_value
    FROM {TABLE}
"""

# group_by value -> column. Allowlist: the f-string below can only ever receive one of these.
_GROUP_COLUMNS: dict[str, str] = {
    "status": "fixed_asset_life_cycle_status",
    "cost_center": "cost_center",
}

# sort_by value -> ORDER BY over the grouped subquery alias ``p``. Allowlist.
_GROUP_ORDER: dict[str, str] = {
    "cost_center": "p.key ASC NULLS LAST",
    "total_assets": "p.asset_count DESC, p.key ASC NULLS LAST",
    "historical_cost": "p.historical_cost DESC NULLS LAST, p.key ASC NULLS LAST",
    "net_book_value": "p.net_book_value DESC NULLS LAST, p.key ASC NULLS LAST",
}


def build_where(status: str | None, cost_center: str | None) -> tuple[str, dict[str, Any]]:
    """WHERE clause and bound parameters for the optional filters."""
    conditions: list[str] = []
    params: dict[str, Any] = {}
    if status:
        conditions.append("fixed_asset_life_cycle_status = :status")
        params["status"] = status
    if cost_center:
        conditions.append("cost_center = :cost_center")
        params["cost_center"] = cost_center
    return ("WHERE " + " AND ".join(conditions) if conditions else ""), params


class AssetRepository:
    def __init__(self, db: ReadOnlyDatabase) -> None:
        self._db = db

    async def portfolio_summary(
        self,
        *,
        group_by: GroupBy,
        status: AssetStatus | None,
        cost_center: str | None,
        sort_by: GroupSort,
        limit: int,
        offset: int,
    ) -> PortfolioSummary:
        where, params = build_where(status, cost_center)
        totals_sql = f"{_TOTALS_SQL} {where}"
        group_column = _GROUP_COLUMNS.get(group_by)  # None for group_by == "none"

        async def work(conn: AsyncConnection) -> tuple[dict[str, Any], Page | None]:
            # One READ ONLY transaction: totals and groups come from the same snapshot.
            totals_row = (await run_select(conn, totals_sql, params))[0]
            page = None
            if group_column is not None:
                group_sql = (
                    f"SELECT {group_column} AS key, {_METRICS} FROM {TABLE} {where} GROUP BY {group_column}"
                )
                page = await fetch_page(
                    conn, group_sql, params, order_by=_GROUP_ORDER[sort_by], limit=limit, offset=offset
                )
            return totals_row, page

        totals_row, page = await self._db.read(work)
        totals = Totals(
            asset_count=int(totals_row["asset_count"]),
            capitalized_count=int(totals_row["capitalized_count"]),
            retired_count=int(totals_row["retired_count"]),
            historical_cost=format_money(totals_row["historical_cost"]),
            salvage_value=format_money(totals_row["salvage_value"]),
            net_book_value=format_money(totals_row["net_book_value"]),
        )
        groups = pagination = None
        if page is not None:
            groups = [
                Group(
                    key=None if row["key"] is None else str(row["key"]),
                    asset_count=int(row["asset_count"]),
                    historical_cost=format_money(row["historical_cost"]),
                    salvage_value=format_money(row["salvage_value"]),
                    net_book_value=format_money(row["net_book_value"]),
                )
                for row in page.items
            ]
            pagination = PageInfo(
                total_groups=page.total,
                count=len(page.items),
                limit=page.limit,
                offset=page.offset,
                has_more=page.has_more,
            )

        hint = None
        if totals.asset_count == 0 and cost_center:
            hint = await self._unknown_cost_center_hint(cost_center)
        elif page is not None and not page.items and page.total > 0:
            hint = f"offset {offset} is past the last group; there are {page.total} groups. Use offset 0."

        return PortfolioSummary(
            as_of_nbv=NBV_AS_OF,
            filters=Filters(status=status, cost_center=cost_center or None),
            totals=totals,
            groups=groups,
            pagination=pagination,
            hint=hint,
        )

    async def _unknown_cost_center_hint(self, requested: str) -> str:
        rows = await self._db.fetch_all(
            f"SELECT DISTINCT cost_center FROM {TABLE} WHERE cost_center IS NOT NULL ORDER BY cost_center LIMIT 25"
        )
        valid = ", ".join(str(r["cost_center"]) for r in rows)
        return (
            f"No assets match cost_center '{requested}' with these filters. "
            f"Valid cost centers: {valid or '(none found)'}."
        )
