"""Regression tests for output sanitization against control/bidi injection."""

from __future__ import annotations

import unittest
from decimal import Decimal

from asset_accounting_mcp.services.client import ReadOnlyDatabase
from asset_accounting_mcp.services.repository import AssetRepository, _clean_row
from asset_accounting_mcp.utils.serialization import sanitize_text
from tests.unit.helpers import FakeEngine, make_settings


class TestSanitization(unittest.TestCase):
    def test_sanitize_text_strips_control_and_bidi_chars(self) -> None:
        raw = "Pump\x00 \x1b[31mRed\x7f \u202eevil\u202c\nOK"
        self.assertEqual(sanitize_text(raw), "Pump [31mRed evil\nOK")

    def test_clean_row_sanitizes_strings_and_preserves_money(self) -> None:
        row = {
            "id": 1,
            "asset_desc": "Boiler\x00\u202eX",
            "historical_cost": Decimal("123.45"),
        }
        cleaned = _clean_row(row)
        self.assertEqual(cleaned["asset_desc"], "BoilerX")
        self.assertEqual(cleaned["historical_cost"], "123.45")


class TestUnknownCostCenterHintSanitized(unittest.IsolatedAsyncioTestCase):
    async def test_unknown_cost_center_hint_strips_control_chars(self) -> None:
        def script(sql: str, _params: dict[str, object]) -> list[dict[str, object]]:
            if "SELECT DISTINCT cost_center" in sql:
                return [{"cost_center": "CC-100"}]
            return [
                {
                    "asset_count": 0,
                    "capitalized_count": 0,
                    "retired_count": 0,
                    "historical_cost": None,
                    "salvage_value": None,
                    "net_book_value": None,
                }
            ]

        repo = AssetRepository(ReadOnlyDatabase(FakeEngine(script), make_settings()))
        summary = await repo.portfolio_summary(
            group_by="none",
            status=None,
            cost_center="BAD\x1b[31m\u202eCC",
            sort_by="cost_center",
            limit=10,
            offset=0,
        )
        self.assertIsNotNone(summary.hint)
        assert summary.hint is not None
        self.assertNotIn("\x1b", summary.hint)
        self.assertNotIn("\u202e", summary.hint)


if __name__ == "__main__":
    unittest.main()
