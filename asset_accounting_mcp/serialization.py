"""Value formatting for tool output."""

from __future__ import annotations

import re
from decimal import Decimal

# Strip ASCII control characters (preserving \n, \r, \t) and Unicode bidirectional overrides.
_UNSAFE_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def sanitize_text(value: str) -> str:
    """Remove control and bidi-override characters from untrusted database or reflected strings."""
    return _UNSAFE_CONTROL_CHARS.sub("", value)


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
