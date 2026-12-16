"""Defence in depth for SQL text. The real boundary is the READ ONLY transaction (and, once gate G0 is
done, a read-only database role); these checks catch mistakes early with a clear error."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

_SELECT_ONLY = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)
_ORDER_ITEM = r"[a-z_][a-z0-9_.]*(?:\s+(?:ASC|DESC))?(?:\s+NULLS\s+(?:FIRST|LAST))?"
_ORDER_BY = re.compile(rf"^{_ORDER_ITEM}(?:\s*,\s*{_ORDER_ITEM})*$", re.IGNORECASE)


def ensure_select(sql: str) -> str:
    """Return ``sql`` if it is a single SELECT/WITH statement, else raise ``ValueError`` (a programming error)."""
    body = sql.strip().rstrip(";").strip()
    if not _SELECT_ONLY.match(body):
        raise ValueError("only SELECT/WITH statements may be run by the read-only client")
    if ";" in body:
        raise ValueError("multiple statements are not allowed")
    return body


def ensure_order_by(clause: str) -> str:
    """Return ``clause`` if it is a plain list of column names with optional ASC/DESC/NULLS, else ``ValueError``.

    ORDER BY text can never be bound as a parameter, so callers must pass values from an allowlist; this check
    makes accidentally passing user input fail loudly.
    """
    if not _ORDER_BY.match(clause.strip()):
        raise ValueError(f"unsafe ORDER BY clause: {clause!r}")
    return clause.strip()


async def run_select(
    conn: AsyncConnection, sql: str, params: Mapping[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Execute a vetted SELECT on ``conn`` and return plain dict rows."""
    result = await conn.execute(text(ensure_select(sql)), dict(params or {}))
    return [dict(row) for row in result.mappings().all()]
