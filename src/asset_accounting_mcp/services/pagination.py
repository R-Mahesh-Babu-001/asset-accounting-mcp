"""Limit/offset pagination with the total in the same round trip (``COUNT(*) OVER()``)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from .guard import ensure_order_by, ensure_select, run_select


@dataclass(frozen=True, slots=True)
class Page:
    items: list[dict[str, Any]]
    total: int
    limit: int
    offset: int

    @property
    def has_more(self) -> bool:
        return self.offset + len(self.items) < self.total


async def fetch_page(
    conn: AsyncConnection,
    select_sql: str,
    params: Mapping[str, Any] | None = None,
    *,
    order_by: str,
    limit: int,
    offset: int,
) -> Page:
    """Fetch one page of ``select_sql`` ordered by ``order_by`` (an allowlisted clause, never user text).

    The total comes from a window function, so it costs no extra statement. If the requested offset is past
    the end the page is empty and carries no total, so a single fallback ``COUNT`` supplies it.
    """
    if limit < 1 or offset < 0:
        raise ValueError("limit must be >= 1 and offset >= 0")
    inner = ensure_select(select_sql)
    order = ensure_order_by(order_by)
    base = dict(params or {})
    rows = await run_select(
        conn,
        f"SELECT p.*, COUNT(*) OVER() AS _total FROM ({inner}) AS p ORDER BY {order} LIMIT :_limit OFFSET :_offset",
        {**base, "_limit": limit, "_offset": offset},
    )
    if rows:
        total = int(rows[0]["_total"])
        items = [{k: v for k, v in row.items() if k != "_total"} for row in rows]
        return Page(items, total, limit, offset)
    if offset == 0:
        return Page([], 0, limit, offset)
    counted = await run_select(conn, f"SELECT COUNT(*) AS n FROM ({inner}) AS p", base)
    return Page([], int(counted[0]["n"]), limit, offset)
