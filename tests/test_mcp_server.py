"""End-to-end FastMCP Client tests for all tools, resources, and prompts."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock, patch

from fastmcp import Client
from fastmcp.exceptions import ToolError

from database import DatabaseError
from server import mcp


class TestMCPServer(unittest.IsolatedAsyncioTestCase):
    async def test_tool_registration_and_annotations(self) -> None:
        async with Client(mcp) as client:
            tools = await client.list_tools()
            names = {t.name for t in tools}
            expected = {
                "get_asset_summary",
                "get_asset_status_summary",
                "search_assets",
                "get_asset_by_id",
                "get_asset_by_fixed_asset",
                "get_asset_by_material",
                "get_asset_by_excel_row",
                "list_cost_centers",
                "get_top_assets",
            }
            self.assertEqual(names, expected)
            for tool in tools:
                self.assertIsNotNone(tool.annotations, f"{tool.name} missing annotations")
                self.assertTrue(tool.annotations.read_only_hint, f"{tool.name} must set read_only_hint=True")
                self.assertFalse(tool.annotations.destructive_hint, f"{tool.name} must set destructive_hint=False")

            resources = await client.list_resources()
            self.assertTrue(any(str(r.uri) == "asset-accounting://schema" for r in resources))

            prompts = await client.list_prompts()
            self.assertTrue(any(p.name == "asset_portfolio_review" for p in prompts))

    async def test_get_asset_summary_empty_and_populated(self) -> None:
        mock_exec = AsyncMock(
            return_value=[
                {
                    "total_records": 996,
                    "capitalized_records": 909,
                    "retired_records": 87,
                    "total_historical_cost": Decimal("1339456835.45"),
                    "total_salvage_value": Decimal("135120087.14"),
                    "total_net_book_value": Decimal("709797842.32"),
                }
            ]
        )
        with patch("server.execute_query", mock_exec):
            async with Client(mcp) as client:
                res = await client.call_tool("get_asset_summary", {})
                self.assertEqual(res.data["total_records"], 996)
                self.assertEqual(res.data["total_historical_cost"], "1339456835.45")

        empty_exec = AsyncMock(
            return_value=[
                {
                    "total_records": 0,
                    "capitalized_records": 0,
                    "retired_records": 0,
                    "total_historical_cost": None,
                    "total_salvage_value": None,
                    "total_net_book_value": None,
                }
            ]
        )
        with patch("server.execute_query", empty_exec):
            async with Client(mcp) as client:
                res = await client.call_tool("get_asset_summary", {})
                self.assertEqual(res.data["total_historical_cost"], "0.00")

    async def test_search_assets_pagination_and_like_escaping(self) -> None:
        captured: list[tuple[str, dict]] = []

        async def fake_exec(query, params=None):
            captured.append((query, params or {}))
            if "COUNT(*)" in query:
                return [{"total_count": 25}]
            return [
                {
                    "id": 1,
                    "asset": "A_100%",
                    "historical_cost": Decimal("500.00"),
                    "cap_date": date(2022, 5, 1),
                }
            ]

        with patch("server.execute_query", side_effect=fake_exec):
            async with Client(mcp) as client:
                res = await client.call_tool(
                    "search_assets",
                    {"search_text": "100%_test", "status": "Capitalized", "limit": 10, "offset": 0},
                )
                self.assertEqual(res.data["total_count"], 25)
                self.assertEqual(res.data["count"], 1)
                self.assertTrue(res.data["has_more"])
                self.assertEqual(res.data["items"][0]["historical_cost"], "500.00")
                self.assertEqual(res.data["items"][0]["cap_date"], "2022-05-01")

        self.assertEqual(captured[0][1]["search"], r"%100\%\_test%")
        self.assertIn(r"ESCAPE '\'", captured[1][0])

    async def test_single_record_lookups_and_not_found(self) -> None:
        with patch("server.execute_query", AsyncMock(return_value=[])):
            async with Client(mcp) as client:
                res = await client.call_tool("get_asset_by_id", {"asset_id": 99999})
                self.assertEqual(res.data, {"found": False, "asset": None})

                res_row = await client.call_tool("get_asset_by_excel_row", {"excel_row": 99999})
                self.assertEqual(res_row.data, {"found": False, "asset": None})

    async def test_list_cost_centers_and_top_assets(self) -> None:
        mock_cc = AsyncMock(
            side_effect=[
                [{"total_count": 1}],
                [
                    {
                        "cost_center": "CC-100",
                        "total_assets": 12,
                        "total_historical_cost": Decimal("1000.00"),
                        "total_salvage_value": Decimal("100.00"),
                        "total_net_book_value": Decimal("800.00"),
                    }
                ],
            ]
        )
        with patch("server.execute_query", mock_cc):
            async with Client(mcp) as client:
                res = await client.call_tool("list_cost_centers", {"sort_by": "net_book_value"})
                self.assertEqual(res.data["total_count"], 1)
                self.assertEqual(res.data["items"][0]["total_net_book_value"], "800.00")

        mock_top = AsyncMock(
            return_value=[{"id": 42, "historical_cost": Decimal("99999.99")}]
        )
        with patch("server.execute_query", mock_top):
            async with Client(mcp) as client:
                res = await client.call_tool("get_top_assets", {"metric": "historical_cost", "limit": 5})
                self.assertEqual(res.data[0]["historical_cost"], "99999.99")

    async def test_invalid_inputs_and_db_errors_raise_tool_error(self) -> None:
        async with Client(mcp) as client:
            with self.assertRaises(ToolError):
                await client.call_tool("search_assets", {"status": "Deleted"})
            with self.assertRaises(ToolError):
                await client.call_tool("get_asset_by_id", {"asset_id": 0})

        with patch("server.execute_query", AsyncMock(side_effect=DatabaseError("Database query failed."))):
            async with Client(mcp) as client:
                with self.assertRaises(ToolError) as ctx:
                    await client.call_tool("get_asset_summary", {})
                self.assertIn("Database query failed.", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
