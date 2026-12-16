"""Typed queries over ``public.asset_accounting_records``.

All SQL is fixed text. Anything that varies is either a bound parameter (filters, limit, offset) or comes from
an allowlist keyed by an enum value (grouping column, ORDER BY clause); user text is never interpolated.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from ..schemas.models import (
    NBV_AS_OF,
    AssetConcise,
    AssetDetailed,
    AssetLookup,
    AssetSearchResult,
    AssetStatus,
    Filters,
    Group,
    GroupBy,
    GroupSort,
    PageInfo,
    PortfolioSummary,
    ResponseFormat,
    SearchSort,
    SortOrder,
    Totals,
)
from ..utils.errors import InvalidRequest
from ..utils.serialization import escape_like, format_money, sanitize_text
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


def _filter_conditions(status: str | None, cost_center: str | None) -> tuple[list[str], dict[str, Any]]:
    conditions: list[str] = []
    params: dict[str, Any] = {}
    if status:
        conditions.append("fixed_asset_life_cycle_status = :status")
        params["status"] = status
    if cost_center:
        conditions.append("cost_center = :cost_center")
        params["cost_center"] = cost_center
    return conditions, params


def build_where(status: str | None, cost_center: str | None) -> tuple[str, dict[str, Any]]:
    """WHERE clause and bound parameters for the optional filters."""
    conditions, params = _filter_conditions(status, cost_center)
    return ("WHERE " + " AND ".join(conditions) if conditions else ""), params


# ---- search ---------------------------------------------------------------------------------------------------

# All 21 columns, in table order. "concise" is a strict subset with identical names.
DETAILED_COLUMNS: tuple[str, ...] = (
    "id", "source_excel_row", "fixed_asset_class", "asset", "fixed_asset", "asset_desc",
    "created_on_excel_serial", "valid_from_excel_serial", "cost_center", "individual_material", "description",
    "fixed_asset_life_cycle_status", "account_determination_group", "created_on_text",
    "valid_from_excel_serial_duplicate", "valid_to_text", "valuation_view", "source_column_d",
    "historical_cost", "salvage_value", "nbv_on_2023_01_31",
)  # fmt: skip
CONCISE_COLUMNS: tuple[str, ...] = (
    "id", "source_excel_row", "asset", "fixed_asset", "asset_desc", "individual_material", "cost_center",
    "fixed_asset_life_cycle_status", "historical_cost", "salvage_value", "nbv_on_2023_01_31",
)  # fmt: skip
_MONEY_COLUMNS = ("historical_cost", "salvage_value", "nbv_on_2023_01_31")

# sort_by value -> column. Allowlist: the ORDER BY text is built only from these and the two directions below.
_SEARCH_SORT_COLUMNS: dict[str, str] = {
    "source_row": "source_excel_row",
    "historical_cost": "historical_cost",
    "net_book_value": "nbv_on_2023_01_31",
    "salvage_value": "salvage_value",
}
_DIRECTIONS = {"asc": "ASC", "desc": "DESC"}
# Searched with a case-insensitive substring match; the numeric material number is compared as text.
_TEXT_SEARCH_EXPRESSIONS = (
    "asset", "fixed_asset", "asset_desc", "description", "CAST(individual_material AS TEXT)",
)  # fmt: skip


def build_search_query(
    *,
    search_text: str | None,
    fixed_asset: str | None,
    material_number: int | None,
    status: str | None,
    cost_center: str | None,
    sort_by: SearchSort,
    sort_order: SortOrder | None,
    response_format: ResponseFormat,
) -> tuple[str, dict[str, Any], str]:
    """Return ``(select_sql, params, order_by)`` for a search. Every user value is a bound parameter; the only
    text interpolated into SQL comes from the allowlists above."""
    try:
        sort_column = _SEARCH_SORT_COLUMNS[sort_by]
        default_order = "asc" if sort_by == "source_row" else "desc"
        direction = _DIRECTIONS[sort_order or default_order]
    except KeyError as exc:
        raise ValueError(f"unsupported sort: sort_by={sort_by!r} sort_order={sort_order!r}") from exc
    columns = DETAILED_COLUMNS if response_format == "detailed" else CONCISE_COLUMNS

    conditions, params = _filter_conditions(status, cost_center)
    text = (search_text or "").strip()
    if text:
        conditions.append("(" + " OR ".join(f"{e} ILIKE :search ESCAPE '\\'" for e in _TEXT_SEARCH_EXPRESSIONS) + ")")
        params["search"] = f"%{escape_like(text)}%"
    exact = (fixed_asset or "").strip()
    if exact:
        conditions.append("fixed_asset = :fixed_asset")
        params["fixed_asset"] = exact
    if material_number is not None:
        conditions.append("individual_material = :material_number")
        params["material_number"] = material_number

    where = "WHERE " + " AND ".join(conditions) if conditions else ""
    select_sql = f"SELECT {', '.join(columns)} FROM {TABLE} {where}".rstrip()
    # NULLs last in both directions so "top N" never starts with empty values; id makes paging deterministic.
    order_by = f"p.{sort_column} {direction} NULLS LAST, p.id ASC"
    return select_sql, params, order_by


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

    async def search_assets(
        self,
        *,
        search_text: str | None,
        fixed_asset: str | None,
        material_number: int | None,
        status: AssetStatus | None,
        cost_center: str | None,
        sort_by: SearchSort,
        sort_order: SortOrder | None,
        limit: int,
        offset: int,
        response_format: ResponseFormat,
    ) -> AssetSearchResult:
        select_sql, params, order_by = build_search_query(
            search_text=search_text, fixed_asset=fixed_asset, material_number=material_number, status=status,
            cost_center=cost_center, sort_by=sort_by, sort_order=sort_order, response_format=response_format,
        )  # fmt: skip
        page = await self._db.fetch_page(select_sql, params, order_by=order_by, limit=limit, offset=offset)

        items: list[AssetDetailed] | list[AssetConcise] = (
            [AssetDetailed(**_clean_row(row)) for row in page.items]
            if response_format == "detailed"
            else [AssetConcise(**_clean_row(row)) for row in page.items]
        )
        next_offset = offset + len(items) if page.has_more else None

        hint = None
        if page.total == 0:
            hint = "0 matches. Widen the filters or shorten search_text (it is a case-insensitive substring match)."
            if cost_center:
                hint = (
                    "0 matches. Check the spelling of cost_center "
                    f"(valid: {await self._cost_center_list()}) or widen the other filters."
                )
        elif not items:
            last = ((page.total - 1) // limit) * limit
            hint = (
                f"offset {offset} is past the end: there are {page.total} matches. "
                f"The last page starts at offset {last}."
            )
        return AssetSearchResult(
            items=items, total_count=page.total, count=len(items), limit=limit, offset=offset,
            has_more=page.has_more, next_offset=next_offset, response_format=response_format, hint=hint,
        )  # fmt: skip

    async def get_asset(self, *, id: int | None, excel_row: int | None) -> AssetLookup:
        """One full record by database id *or* by original spreadsheet row; exactly one must be given."""
        if (id is None) == (excel_row is None):
            raise InvalidRequest(
                "Provide exactly one of `id` or `excel_row` (not both, not neither). "
                "If you only have a name, code or cost center, search first to get an identifier."
            )
        if id is not None:
            column, key, value = "id", "id", id
            missing = f"No asset has id {id}."
        else:
            assert excel_row is not None
            column, key, value = "source_excel_row", "excel_row", excel_row
            missing = f"No asset is on spreadsheet row {excel_row}."
        rows = await self._db.fetch_all(
            f"SELECT {', '.join(DETAILED_COLUMNS)} FROM {TABLE} WHERE {column} = :{key}", {key: value}
        )
        if not rows:
            return AssetLookup(
                found=False,
                asset=None,
                hint=(
                    f"{missing} Use assetacct_search_assets to find assets by text, fixed_asset, material_number, "
                    "status or cost_center; every result lists its id and source_excel_row."
                ),
            )
        return AssetLookup(found=True, asset=AssetDetailed(**_clean_row(rows[0])), hint=None)

    async def _cost_center_list(self) -> str:
        rows = await self._db.fetch_all(
            f"SELECT DISTINCT cost_center FROM {TABLE} WHERE cost_center IS NOT NULL ORDER BY cost_center LIMIT 25"
        )
        return ", ".join(str(r["cost_center"]) for r in rows) or "(none found)"

    async def _unknown_cost_center_hint(self, requested: str) -> str:
        safe_requested = sanitize_text(requested)[:100]
        return (
            f"No assets match cost_center '{safe_requested}' with these filters. "
            f"Valid cost centers: {await self._cost_center_list()}."
        )


def _clean_row(row: dict[str, Any]) -> dict[str, Any]:
    """Money columns become exact strings; text columns are sanitized; everything else passes through."""
    cleaned: dict[str, Any] = {}
    for k, v in row.items():
        if k in _MONEY_COLUMNS:
            cleaned[k] = format_money(v)
        elif isinstance(v, str):
            cleaned[k] = sanitize_text(v)
        else:
            cleaned[k] = v
    return cleaned
