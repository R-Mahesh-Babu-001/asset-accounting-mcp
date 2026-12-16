"""JSON-safe serialization and SQL query helper utilities."""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Iterable, Mapping
from uuid import UUID


def serialize_value(value: Any) -> Any:
    """Convert database column values into JSON-serializable primitives.

    Monetary Decimal values are converted to strings to preserve exact precision.
    """
    if value is None:
        return None
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    if isinstance(value, Mapping):
        return {k: serialize_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [serialize_value(v) for v in value]
    return value


def serialize_rows(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Convert an iterable of database row mappings into JSON-friendly dicts."""
    return [{key: serialize_value(val) for key, val in row.items()} for row in rows]


def format_monetary(value: Any) -> str:
    """Format an aggregate numeric/Decimal value as a string, defaulting NULL to '0.00'."""
    if value is None:
        return "0.00"
    return str(value)


def escape_like(value: str) -> str:
    """Escape SQL LIKE/ILIKE wildcard characters (\\, %, _) for literal matching."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
