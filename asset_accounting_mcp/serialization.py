"""Value formatting for tool output."""

from __future__ import annotations

from decimal import Decimal


def format_money(value: Decimal | int | float | str | None) -> str | None:
    """Exact decimal string, never scientific notation. ``None`` stays ``None`` (an empty sum is not zero)."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return format(value, "f")
    return format(Decimal(str(value)), "f")


def escape_like(value: str) -> str:
    """Escape LIKE/ILIKE wildcards (backslash, %, _) so the text matches literally. Pair with ESCAPE '\\'."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
