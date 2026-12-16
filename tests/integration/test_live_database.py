"""Live-database checks. Opt-in:  RUN_INTEGRATION=1 uv run python -m unittest tests.integration.test_live_database

Reads the developer's real .env (DATABASE_URL). Only SELECT statements (incl. pg_sleep) are sent, plus one
CREATE TEMP TABLE that is *expected to be refused* by the read-only transaction.
"""

import dataclasses
import os
import unittest
from decimal import Decimal

from asset_accounting_mcp.config import Settings, load_env_file
from asset_accounting_mcp.db.client import ReadOnlyDatabase
from asset_accounting_mcp.db.guard import run_select
from asset_accounting_mcp.db.repository import AssetRepository
from asset_accounting_mcp.errors import DatabaseQueryError, DatabaseTimeout

EXPECTED = {"asset_count": 996, "capitalized_count": 909, "retired_count": 87,
            "historical_cost": "1339456835.45", "salvage_value": "135120087.14", "net_book_value": "709797842.32"}


@unittest.skipUnless(os.environ.get("RUN_INTEGRATION") == "1", "set RUN_INTEGRATION=1 to run against the live database")
class TestLive(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        load_env_file()
        self.settings = Settings.from_env()
        self.db = ReadOnlyDatabase.from_settings(self.settings)
        self.repo = AssetRepository(self.db)

    async def asyncTearDown(self):
        await self.db.aclose()

    async def summary(self, **kw):
        base = dict(group_by="none", status=None, cost_center=None, sort_by="cost_center", limit=100, offset=0)
        return await self.repo.portfolio_summary(**{**base, **kw})

    async def test_overall_totals_match_the_known_figures(self):
        out = await self.summary()
        self.assertEqual(out.totals.model_dump(), EXPECTED)

    async def test_group_sums_equal_the_totals_for_both_groupings(self):
        for group_by in ("status", "cost_center"):
            with self.subTest(group_by=group_by):
                out = await self.summary(group_by=group_by)
                self.assertFalse(out.pagination.has_more)
                self.assertEqual(sum(g.asset_count for g in out.groups), EXPECTED["asset_count"])
                for metric in ("historical_cost", "salvage_value", "net_book_value"):
                    total = sum((Decimal(g_val) for g in out.groups if (g_val := getattr(g, metric)) is not None), Decimal(0))
                    self.assertEqual(total, Decimal(EXPECTED[metric]), metric)

    async def test_status_filter_matches_the_group_row(self):
        retired = await self.summary(status="Retired")
        self.assertEqual(retired.totals.asset_count, EXPECTED["retired_count"])
        self.assertEqual(retired.totals.capitalized_count, 0)

    async def test_pagination_walks_every_group_exactly_once(self):
        first = await self.summary(group_by="cost_center", limit=2, offset=0)
        keys, offset = [], 0
        page = first
        while True:
            keys += [g.key for g in page.groups]
            if not page.pagination.has_more:
                break
            offset += page.pagination.count
            page = await self.summary(group_by="cost_center", limit=2, offset=offset)
        self.assertEqual(len(keys), first.pagination.total_groups)
        self.assertEqual(len(keys), len(set(keys)))

    async def test_unknown_cost_center_hint_lists_real_ones(self):
        out = await self.summary(cost_center="NO-SUCH-COST-CENTER")
        self.assertEqual(out.totals.asset_count, 0)
        self.assertIn("Valid cost centers:", out.hint)

    async def test_transaction_is_read_only_even_though_the_role_may_not_be(self):
        async def probe(conn):
            return (await run_select(conn, "SELECT current_setting('transaction_read_only') AS v"))[0]["v"]
        self.assertEqual(await self.db.read(probe), "on")

        from sqlalchemy import text
        async def try_write(conn):
            await conn.execute(text("CREATE TEMP TABLE _should_be_refused (a int)"))
        with self.assertRaises(DatabaseQueryError):  # SQLSTATE 25006 read_only_sql_transaction
            await self.db.read(try_write, idempotent=False)

    async def test_statement_timeout_is_enforced_through_the_pooler(self):
        short = dataclasses.replace(self.settings, db_statement_timeout_ms=1000)
        db = ReadOnlyDatabase.from_settings(short)
        try:
            with self.assertRaises(DatabaseTimeout):
                await db.fetch_all("SELECT pg_sleep(5)")
        finally:
            await db.aclose()


if __name__ == "__main__":
    unittest.main()
