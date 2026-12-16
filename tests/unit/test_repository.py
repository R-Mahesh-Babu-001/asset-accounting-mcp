import unittest
from decimal import Decimal

from asset_accounting_mcp.services.client import ReadOnlyDatabase
from asset_accounting_mcp.services.repository import AssetRepository, build_where
from asset_accounting_mcp.utils.serialization import format_money
from tests.unit.helpers import FakeEngine, make_settings

INJECTION = "x'; DROP TABLE public.asset_accounting_records; --"

TOTALS = {"asset_count": 996, "capitalized_count": 909, "retired_count": 87,
          "historical_cost": Decimal("1339456835.45"), "salvage_value": Decimal("135120087.14"),
          "net_book_value": Decimal("709797842.32")}
EMPTY = {"asset_count": 0, "capitalized_count": 0, "retired_count": 0,
         "historical_cost": None, "salvage_value": None, "net_book_value": None}


def make_repo(script):
    engine = FakeEngine(script)
    return AssetRepository(ReadOnlyDatabase(engine, make_settings())), engine


def statements(engine):
    return [sql for conn in engine.conns for sql, _ in conn.executed if not sql.startswith("SET LOCAL")]


class TestFormatMoney(unittest.TestCase):
    def test_exact_strings(self):
        self.assertEqual(format_money(Decimal("1339456835.45")), "1339456835.45")
        self.assertEqual(format_money(Decimal("1E+3")), "1000")  # never scientific notation
        self.assertEqual(format_money(Decimal("-0.10")), "-0.10")
        self.assertEqual(format_money(0.1), "0.1")
        self.assertIsNone(format_money(None))


class TestBuildWhere(unittest.TestCase):
    def test_values_are_bound_never_interpolated(self):
        where, params = build_where("Retired", INJECTION)
        self.assertEqual(where, "WHERE fixed_asset_life_cycle_status = :status AND cost_center = :cost_center")
        self.assertEqual(params, {"status": "Retired", "cost_center": INJECTION})
        self.assertNotIn("DROP", where)
        self.assertEqual(build_where(None, None), ("", {}))


class TestPortfolioSummary(unittest.IsolatedAsyncioTestCase):
    async def test_totals_only_runs_one_statement(self):
        repo, engine = make_repo(lambda sql, p: [TOTALS])
        out = await repo.portfolio_summary(group_by="none", status=None, cost_center=None, sort_by="cost_center", limit=100, offset=0)
        self.assertEqual(len(statements(engine)), 1)
        self.assertEqual(out.totals.asset_count, 996)
        self.assertEqual(out.totals.net_book_value, "709797842.32")
        self.assertEqual((out.groups, out.pagination, out.hint), (None, None, None))
        self.assertEqual(out.as_of_nbv, "2023-01-31")

    async def test_grouped_by_cost_center(self):
        def script(sql, params):
            if "capitalized_count" in sql:
                return [TOTALS]
            return [{"key": "CC-1", "asset_count": 600, "historical_cost": Decimal("10.50"), "salvage_value": Decimal("1"),
                     "net_book_value": Decimal("5"), "_total": 3},
                    {"key": None, "asset_count": 5, "historical_cost": None, "salvage_value": None,
                     "net_book_value": None, "_total": 3}]
        repo, engine = make_repo(script)
        out = await repo.portfolio_summary(group_by="cost_center", status=None, cost_center=None, sort_by="total_assets", limit=2, offset=0)
        self.assertEqual([g.key for g in out.groups], ["CC-1", None])
        self.assertEqual(out.groups[0].historical_cost, "10.50")
        self.assertIsNone(out.groups[1].historical_cost)
        self.assertEqual((out.pagination.total_groups, out.pagination.count, out.pagination.has_more), (3, 2, True))
        grouped_sql = statements(engine)[1]
        self.assertIn("GROUP BY cost_center", grouped_sql)
        self.assertIn("p.asset_count DESC, p.key ASC NULLS LAST", grouped_sql)  # allowlisted ORDER BY for sort_by

    async def test_group_by_status_uses_status_column(self):
        repo, engine = make_repo(lambda sql, p: [TOTALS] if "capitalized_count" in sql else [])
        await repo.portfolio_summary(group_by="status", status=None, cost_center=None, sort_by="cost_center", limit=10, offset=0)
        self.assertIn("GROUP BY fixed_asset_life_cycle_status", statements(engine)[1])

    async def test_injection_text_only_ever_travels_as_a_parameter(self):
        repo, engine = make_repo(lambda sql, p: [TOTALS])
        await repo.portfolio_summary(group_by="none", status=None, cost_center=INJECTION, sort_by="cost_center", limit=1, offset=0)
        self.assertFalse(any("DROP" in sql for sql in statements(engine)))
        sent = [p for conn in engine.conns for _, p in conn.executed]
        self.assertTrue(any(p.get("cost_center") == INJECTION for p in sent))

    async def test_unknown_cost_center_returns_zeros_and_a_hint_with_valid_values(self):
        def script(sql, params):
            if "capitalized_count" in sql:
                return [EMPTY]
            if "DISTINCT cost_center" in sql:
                return [{"cost_center": "CC-1"}, {"cost_center": "CC-2"}]
            return []
        repo, _ = make_repo(script)
        out = await repo.portfolio_summary(group_by="none", status=None, cost_center="NOPE", sort_by="cost_center", limit=10, offset=0)
        self.assertEqual(out.totals.asset_count, 0)
        self.assertIsNone(out.totals.historical_cost)  # an empty sum is null, not 0
        self.assertIn("CC-1, CC-2", out.hint)
        self.assertIn("'NOPE'", out.hint)

    async def test_offset_past_the_end_gets_a_hint(self):
        def script(sql, params):
            if "capitalized_count" in sql:
                return [TOTALS]
            if "COUNT(*) AS n" in sql:
                return [{"n": 3}]
            return []
        repo, _ = make_repo(script)
        out = await repo.portfolio_summary(group_by="status", status=None, cost_center=None, sort_by="cost_center", limit=10, offset=40)
        self.assertEqual(out.groups, [])
        self.assertIn("past the last group", out.hint)
        self.assertEqual(out.pagination.total_groups, 3)


if __name__ == "__main__":
    unittest.main()
