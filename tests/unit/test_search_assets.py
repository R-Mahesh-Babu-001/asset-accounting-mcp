import json
import re
import unittest
from decimal import Decimal

from mcp import Client

from asset_accounting_mcp.services.client import ReadOnlyDatabase
from asset_accounting_mcp.services.repository import (
    CONCISE_COLUMNS,
    DETAILED_COLUMNS,
    AssetRepository,
    build_search_query,
)
from asset_accounting_mcp.tools import search
from asset_accounting_mcp.utils.serialization import escape_like
from tests.unit.helpers import FakeEngine, make_server, make_settings

INJECTION = "x'; DROP TABLE public.asset_accounting_records; --"
ARGS = {"search_text": None, "fixed_asset": None, "material_number": None, "status": None, "cost_center": None,
            "sort_by": "source_row", "sort_order": None, "limit": 20, "offset": 0, "response_format": "concise"}


BUILD_ARGS = {k: v for k, v in ARGS.items() if k not in ("limit", "offset")}


def full_row(n=1, **over):
    row = {
        "id": n, "source_excel_row": 100 + n, "fixed_asset_class": 7, "asset": f"A-{n}", "fixed_asset": f"FA-{n}",
        "asset_desc": "Pump", "created_on_excel_serial": 44000, "valid_from_excel_serial": 44001, "cost_center": "CC-1",
        "individual_material": 5000 + n, "description": "Centrifugal pump", "fixed_asset_life_cycle_status": "Capitalized",
        "account_determination_group": "G1", "created_on_text": "2020-01-01", "valid_from_excel_serial_duplicate": 44001,
        "valid_to_text": "9999-12-31", "valuation_view": "01", "source_column_d": "d",
        "historical_cost": Decimal("1000.50"), "salvage_value": Decimal("10.00"), "nbv_on_2023_01_31": Decimal("500.25"),
    }
    row.update(over)
    return row


def selected_columns(sql):
    """Column names in the inner SELECT list, like a real database would return."""
    m = re.search(r"FROM \(SELECT (.*?) FROM public\.", sql, re.DOTALL)
    return {c.strip() for c in m.group(1).split(",")} if m else None


def page_script(rows, total, cost_centers=("CC-1", "CC-2"), count=None):
    def script(sql, params):
        if "OVER()" in sql:
            cols = selected_columns(sql)
            return [{**{k: v for k, v in r.items() if cols is None or k in cols}, "_total": total} for r in rows]
        if "COUNT(*) AS n" in sql:
            return [{"n": count if count is not None else total}]
        if "DISTINCT cost_center" in sql:
            return [{"cost_center": c} for c in cost_centers]
        return []
    return script


def make_repo(script):
    engine = FakeEngine(script)
    return AssetRepository(ReadOnlyDatabase(engine, make_settings())), engine


def sql_of(engine):
    return [s for c in engine.conns for s, _ in c.executed if not s.startswith("SET LOCAL")]


class TestEscapeLike(unittest.TestCase):
    def test_wildcards_and_backslash_are_escaped(self):
        self.assertEqual(escape_like(r"100%_test\val"), r"100\%\_test\\val")
        self.assertEqual(escape_like("plain"), "plain")


class TestColumns(unittest.TestCase):
    def test_concise_is_a_strict_subset_of_detailed_with_identical_names(self):
        self.assertEqual(len(DETAILED_COLUMNS), 21)
        self.assertEqual(len(set(DETAILED_COLUMNS)), 21)
        self.assertTrue(set(CONCISE_COLUMNS) < set(DETAILED_COLUMNS))
        self.assertEqual(len(CONCISE_COLUMNS), 11)


class TestBuildSearchQuery(unittest.TestCase):
    def build(self, **over):
        return build_search_query(**{**BUILD_ARGS, **over})

    def test_no_filters_no_where_and_natural_order_with_stable_tiebreak(self):
        sql, params, order = self.build()
        self.assertNotIn("WHERE", sql)
        self.assertEqual(params, {})
        self.assertEqual(order, "p.source_excel_row ASC NULLS LAST, p.id ASC")

    def test_text_search_is_escaped_bound_and_case_insensitive(self):
        sql, params, _ = self.build(search_text=r"100%_x\y")
        self.assertEqual(params, {"search": r"%100\%\_x\\y%"})
        for col in ("asset", "fixed_asset", "asset_desc", "description"):
            self.assertIn(f"{col} ILIKE :search ESCAPE", sql)
        self.assertIn("CAST(individual_material AS TEXT) ILIKE :search ESCAPE", sql)

    def test_every_filter_is_a_bound_parameter(self):
        sql, params, _ = self.build(search_text=INJECTION, fixed_asset=INJECTION, status="Retired",
                                    cost_center=INJECTION, material_number=42)
        self.assertNotIn("DROP", sql)
        self.assertNotIn(INJECTION, sql)
        self.assertEqual(params["fixed_asset"], INJECTION)
        self.assertEqual((params["status"], params["material_number"]), ("Retired", 42))
        self.assertEqual(sql.count(" AND "), 4)  # five filters (status, cost_center, text, fixed_asset, material) joined

    def test_material_number_zero_is_a_real_filter(self):
        sql, params, _ = self.build(material_number=0)
        self.assertIn("individual_material = :material_number", sql)
        self.assertEqual(params["material_number"], 0)

    def test_sort_allowlist_and_default_directions(self):
        expected = {
            ("source_row", None): "p.source_excel_row ASC NULLS LAST, p.id ASC",
            ("historical_cost", None): "p.historical_cost DESC NULLS LAST, p.id ASC",
            ("net_book_value", None): "p.nbv_on_2023_01_31 DESC NULLS LAST, p.id ASC",
            ("salvage_value", None): "p.salvage_value DESC NULLS LAST, p.id ASC",
            ("net_book_value", "asc"): "p.nbv_on_2023_01_31 ASC NULLS LAST, p.id ASC",
            ("source_row", "desc"): "p.source_excel_row DESC NULLS LAST, p.id ASC",
        }
        for (sort_by, sort_order), order in expected.items():
            with self.subTest(sort_by=sort_by, sort_order=sort_order):
                self.assertEqual(self.build(sort_by=sort_by, sort_order=sort_order)[2], order)

    def test_unknown_sort_values_cannot_reach_sql(self):
        for bad in ({"sort_by": "id; DROP TABLE x"}, {"sort_order": "sideways"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.build(**bad)

    def test_selected_columns_follow_response_format(self):
        concise = self.build(response_format="concise")[0]
        detailed = self.build(response_format="detailed")[0]
        for col in CONCISE_COLUMNS:
            self.assertIn(col, concise)
        self.assertNotIn("source_column_d", concise)
        for col in DETAILED_COLUMNS:
            self.assertIn(col, detailed)


class TestSearchRepository(unittest.IsolatedAsyncioTestCase):
    async def test_page_fields_and_money_as_strings(self):
        repo, engine = make_repo(page_script([full_row(1), full_row(2)], total=5))
        out = await repo.search_assets(**{**ARGS, "limit": 2})
        self.assertEqual((out.total_count, out.count, out.limit, out.offset), (5, 2, 2, 0))
        self.assertEqual((out.has_more, out.next_offset, out.hint), (True, 2, None))
        self.assertEqual(out.items[0].historical_cost, "1000.50")
        self.assertEqual(len(sql_of(engine)), 1, "one statement per normal call")

    async def test_last_page_has_no_next_offset(self):
        repo, _ = make_repo(page_script([full_row(5)], total=5))
        out = await repo.search_assets(**{**ARGS, "limit": 2, "offset": 4})
        self.assertEqual((out.has_more, out.next_offset), (False, None))

    async def test_concise_and_detailed_row_shapes(self):
        repo, _ = make_repo(page_script([full_row(1)], total=1))
        concise = await repo.search_assets(**ARGS)
        detailed = await repo.search_assets(**{**ARGS, "response_format": "detailed"})
        c, d = concise.items[0].model_dump(), detailed.items[0].model_dump()
        self.assertEqual(set(c), set(CONCISE_COLUMNS))
        self.assertEqual(set(d), set(DETAILED_COLUMNS))
        self.assertTrue(all(c[k] == d[k] for k in c), "concise values equal detailed values")

    async def test_no_matches_gives_a_recovery_hint(self):
        repo, _ = make_repo(page_script([], total=0))
        out = await repo.search_assets(**{**ARGS, "search_text": "zzz"})
        self.assertEqual((out.items, out.total_count, out.has_more, out.next_offset), ([], 0, False, None))
        self.assertIn("0 matches", out.hint)
        self.assertIn("search_text", out.hint)

    async def test_no_matches_with_cost_center_lists_valid_ones(self):
        repo, _ = make_repo(page_script([], total=0, cost_centers=("CC-1", "CC-2")))
        out = await repo.search_assets(**{**ARGS, "cost_center": "NOPE"})
        self.assertIn("CC-1, CC-2", out.hint)

    async def test_offset_past_the_end_reports_last_valid_offset(self):
        repo, _ = make_repo(page_script([], total=45, count=45))
        out = await repo.search_assets(**{**ARGS, "limit": 20, "offset": 200})
        self.assertEqual((out.items, out.total_count, out.has_more), ([], 45, False))
        self.assertIn("offset 40", out.hint)

    async def test_whitespace_only_text_filters_are_treated_as_absent(self):
        # the tool layer strips; the repository must also tolerate it
        sql, params, _ = build_search_query(**{**BUILD_ARGS, "search_text": "   ", "fixed_asset": "  "})
        self.assertNotIn("WHERE", sql)
        self.assertEqual(params, {})


class TestSearchToolInProcess(unittest.IsolatedAsyncioTestCase):
    async def call(self, args, rows=(), total=0):
        server, engine = make_server(page_script(list(rows), total))
        async with Client(server) as client:
            return await client.call_tool(search.NAME, args), engine

    async def test_listed_with_the_expected_strict_schema(self):
        server, _ = make_server()
        async with Client(server) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
        tool = tools["assetacct_search_assets"]
        props = tool.input_schema["properties"]
        self.assertEqual(set(props), {"search_text", "fixed_asset", "material_number", "status", "cost_center",
                                      "sort_by", "sort_order", "limit", "offset", "response_format"})
        self.assertEqual(props["limit"]["default"], 20)
        self.assertEqual(props["limit"]["maximum"], 100)
        self.assertEqual(props["response_format"]["enum"], ["concise", "detailed"])
        self.assertEqual(props["sort_by"]["enum"], ["source_row", "historical_cost", "net_book_value", "salvage_value"])
        self.assertEqual(tool.input_schema.get("required", []), [], "everything optional")

    async def test_concise_structured_output_has_exactly_the_concise_fields(self):
        result, _ = await self.call({}, [full_row(1)], 1)
        self.assertFalse(result.is_error)
        item = result.structured_content["items"][0]
        self.assertEqual(set(item), set(CONCISE_COLUMNS))
        self.assertIsInstance(item["historical_cost"], str)
        self.assertIsInstance(item["id"], int)
        self.assertEqual(result.structured_content["response_format"], "concise")
        # the text block carries the same JSON
        self.assertEqual(json.loads(result.content[0].text), result.structured_content)

    async def test_detailed_structured_output_has_all_21_columns(self):
        result, _ = await self.call({"response_format": "detailed"}, [full_row(1)], 1)
        self.assertEqual(set(result.structured_content["items"][0]), set(DETAILED_COLUMNS))

    async def test_invalid_inputs_are_tool_errors_that_name_the_field(self):
        cases = [({"limit": 0}, "limit"), ({"limit": 101}, "limit"), ({"offset": -1}, "offset"),
                 ({"sort_by": "color"}, "sort_by"), ({"sort_order": "up"}, "sort_order"),
                 ({"status": "Lost"}, "status"), ({"material_number": -5}, "material_number"),
                 ({"search_text": "x" * 201}, "search_text"), ({"response_format": "full"}, "response_format"),
                 ({"materialnumber": 5}, "materialnumber")]
        for args, field in cases:
            with self.subTest(args=args):
                result, engine = await self.call(args)
                self.assertTrue(result.is_error)
                self.assertIn(field, result.content[0].text)
                self.assertEqual(engine.connect_calls, 0, "invalid input must never reach the database")

    async def test_whitespace_only_text_is_ignored_by_the_tool(self):
        result, engine = await self.call({"search_text": "   ", "fixed_asset": " "}, [full_row(1)], 1)
        self.assertFalse(result.is_error)
        self.assertNotIn("ILIKE", " ".join(sql_of(engine)))

    async def test_database_failure_is_a_clean_actionable_tool_error(self):
        server, engine = make_server()
        engine.connect_errors = [OSError("connection refused: db.example.test:5432")] * 5
        async with Client(server) as client:
            result = await client.call_tool(search.NAME, {})
        self.assertTrue(result.is_error)
        text = result.content[0].text
        self.assertIn("Retry", text)
        for leak in ("db.example.test", "5432", "OSError", "Traceback"):
            self.assertNotIn(leak, text)


if __name__ == "__main__":
    unittest.main()
