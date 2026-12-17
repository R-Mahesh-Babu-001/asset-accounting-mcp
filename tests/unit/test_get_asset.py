import json
import re
import unittest

from mcp import Client

from asset_accounting_mcp.services.client import ReadOnlyDatabase
from asset_accounting_mcp.services.repository import DETAILED_COLUMNS, AssetRepository
from asset_accounting_mcp.tools import get_asset
from asset_accounting_mcp.utils.errors import InvalidRequest
from tests.unit.helpers import FakeEngine, make_server, make_settings
from tests.unit.test_search_assets import full_row

MAX_BIGINT = 9_223_372_036_854_775_807
MAX_INT4 = 2_147_483_647


def one_row_script(row):
    def script(sql, params):
        return [row] if row is not None else []
    return script


def make_repo(row):
    engine = FakeEngine(one_row_script(row))
    return AssetRepository(ReadOnlyDatabase(engine, make_settings())), engine


def statements(engine):
    return [(s, p) for c in engine.conns for s, p in c.executed if not s.startswith("SET LOCAL")]


class TestGetAssetRepository(unittest.IsolatedAsyncioTestCase):
    async def test_by_id_uses_a_bound_primary_key_lookup(self):
        repo, engine = make_repo(full_row(5))
        out = await repo.get_asset(id=5, excel_row=None)
        (sql, params), = statements(engine)
        self.assertIn("WHERE id = :id", sql)
        self.assertEqual(params, {"id": 5})
        self.assertTrue(out.found)
        self.assertEqual((out.hint, out.asset.id), (None, 5))

    async def test_by_excel_row_uses_the_unique_spreadsheet_row(self):
        repo, engine = make_repo(full_row(5))
        await repo.get_asset(id=None, excel_row=105)
        (sql, params), = statements(engine)
        self.assertIn("WHERE source_excel_row = :excel_row", sql)
        self.assertEqual(params, {"excel_row": 105})

    async def test_returns_all_21_columns_with_money_as_strings(self):
        repo, _ = make_repo(full_row(5))
        out = await repo.get_asset(id=5, excel_row=None)
        dumped = out.asset.model_dump()
        self.assertEqual(set(dumped), set(DETAILED_COLUMNS))
        self.assertEqual(dumped["historical_cost"], "1000.50")
        self.assertIsInstance(dumped["individual_material"], int)

    async def test_selects_exactly_the_detailed_columns(self):
        repo, engine = make_repo(full_row(5))
        await repo.get_asset(id=5, excel_row=None)
        sql = statements(engine)[0][0]
        listed = re.search(r"SELECT (.*?) FROM", sql, re.DOTALL).group(1)
        self.assertEqual([c.strip() for c in listed.split(",")], list(DETAILED_COLUMNS))

    async def test_not_found_is_a_normal_result_with_a_recovery_hint(self):
        repo, _ = make_repo(None)
        for kwargs, needle in (({"id": 999, "excel_row": None}, "id 999"), ({"id": None, "excel_row": 888}, "row 888")):
            with self.subTest(kwargs=kwargs):
                out = await repo.get_asset(**kwargs)
                self.assertEqual((out.found, out.asset), (False, None))
                self.assertIn(needle, out.hint)
                self.assertIn("assetacct_search_assets", out.hint)

    async def test_exactly_one_identifier_enforced_before_any_database_access(self):
        repo, engine = make_repo(full_row(1))
        for kwargs in ({"id": None, "excel_row": None}, {"id": 1, "excel_row": 2}):
            with self.subTest(kwargs=kwargs), self.assertRaises(InvalidRequest) as ctx:
                await repo.get_asset(**kwargs)
            self.assertIn("exactly one of", ctx.exception.user_message)
        self.assertEqual(engine.connect_calls, 0)

    async def test_zero_is_not_confused_with_missing(self):
        repo, engine = make_repo(None)
        out = await repo.get_asset(id=0, excel_row=None)  # tool schema forbids 0; the repository must still be exact
        self.assertFalse(out.found)
        self.assertEqual(statements(engine)[0][1], {"id": 0})


class TestGetAssetTool(unittest.IsolatedAsyncioTestCase):
    async def call(self, args, row=None):
        server, engine = make_server(one_row_script(row))
        async with Client(server) as client:
            return await client.call_tool(get_asset.NAME, args), engine

    async def test_input_schema(self):
        server, _ = make_server()
        async with Client(server) as client:
            tool = {t.name: t for t in (await client.list_tools()).tools}[get_asset.NAME]
        props = tool.input_schema["properties"]
        self.assertEqual(set(props), {"id", "excel_row"})
        self.assertEqual(tool.input_schema.get("required", []), [])
        id_int = next(b for b in props["id"]["anyOf"] if b.get("type") == "integer")
        row_int = next(b for b in props["excel_row"]["anyOf"] if b.get("type") == "integer")
        self.assertEqual((id_int["minimum"], id_int["maximum"]), (1, MAX_BIGINT))
        self.assertEqual((row_int["minimum"], row_int["maximum"]), (1, MAX_INT4))
        self.assertEqual(tool.output_schema["required"], ["found", "asset", "hint"])

    async def test_found_structured_output(self):
        result, _ = await self.call({"id": 5}, full_row(5))
        self.assertFalse(result.is_error)
        sc = result.structured_content
        self.assertEqual((sc["found"], sc["hint"]), (True, None))
        self.assertEqual(set(sc["asset"]), set(DETAILED_COLUMNS))
        self.assertEqual(json.loads(result.content[0].text), sc)

    async def test_not_found_is_not_a_tool_error(self):
        result, _ = await self.call({"excel_row": 7})
        self.assertFalse(result.is_error)
        self.assertEqual((result.structured_content["found"], result.structured_content["asset"]), (False, None))

    async def test_wrong_identifier_combinations_are_tool_errors_that_say_how_to_fix_it(self):
        for args in ({}, {"id": 1, "excel_row": 2}):
            with self.subTest(args=args):
                result, engine = await self.call(args, full_row(1))
                self.assertTrue(result.is_error)
                self.assertIn("Provide exactly one of `id` or `excel_row`", result.content[0].text)
                self.assertEqual(engine.connect_calls, 0)

    async def test_out_of_range_and_wrong_types_never_reach_the_database(self):
        cases = [({"id": 0}, "id"), ({"id": -3}, "id"), ({"id": MAX_BIGINT + 1}, "id"), ({"excel_row": 0}, "excel_row"),
                 ({"excel_row": MAX_INT4 + 1}, "excel_row"), ({"id": "abc"}, "id"), ({"id": 1.5}, "id"),
                 ({"row": 5}, "row")]
        for args, field in cases:
            with self.subTest(args=args):
                result, engine = await self.call(args, full_row(1))
                self.assertTrue(result.is_error)
                self.assertIn(field, result.content[0].text)
                self.assertEqual(engine.connect_calls, 0)

    async def test_database_failure_is_clean_and_actionable(self):
        server, engine = make_server()
        engine.connect_errors = [OSError("refused db.example.test:5432")] * 5
        async with Client(server) as client:
            result = await client.call_tool(get_asset.NAME, {"id": 1})
        self.assertTrue(result.is_error)
        for leak in ("db.example.test", "5432", "OSError", "Traceback"):
            self.assertNotIn(leak, result.content[0].text)
        self.assertIn("Retry", result.content[0].text)


if __name__ == "__main__":
    unittest.main()
