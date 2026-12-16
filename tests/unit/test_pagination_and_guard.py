import unittest

from asset_accounting_mcp.services.guard import ensure_order_by, ensure_select
from asset_accounting_mcp.services.pagination import Page, fetch_page
from tests.unit.helpers import FakeConn


class TestGuard(unittest.TestCase):
    def test_select_and_with_allowed(self):
        self.assertEqual(ensure_select("  SELECT 1;  "), "SELECT 1")
        ensure_select("with x as (select 1) select * from x")

    def test_everything_else_rejected(self):
        for sql in ("DELETE FROM t", "UPDATE t SET a=1", "INSERT INTO t VALUES (1)", "DROP TABLE t",
                    "SELECT 1; DROP TABLE t", "COPY t TO PROGRAM 'x'", "", "SET ROLE postgres"):
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                ensure_select(sql)

    def test_order_by_allowlist_shape(self):
        for ok in ("p.key ASC NULLS LAST", "p.asset_count DESC, p.key ASC NULLS LAST", "name"):
            self.assertEqual(ensure_order_by(ok), ok)
        for bad in ("name; DROP TABLE t", "name -- x", "(SELECT 1)", "name DESC, (select 1)", "1 OR 1=1", ""):
            with self.subTest(clause=bad), self.assertRaises(ValueError):
                ensure_order_by(bad)


def conn_with(rows_for_page, count=None):
    def script(sql, params):
        if "OVER()" in sql:
            return rows_for_page
        if "COUNT(*) AS n" in sql:
            return [{"n": count}]
        return []
    return FakeConn(script)


class TestFetchPage(unittest.IsolatedAsyncioTestCase):
    async def test_total_comes_from_window_function_without_extra_query(self):
        conn = conn_with([{"key": "a", "_total": 7}, {"key": "b", "_total": 7}])
        page = await fetch_page(conn, "SELECT key FROM t WHERE x = :x", {"x": 1}, order_by="p.key ASC", limit=2, offset=0)
        self.assertEqual(page, Page([{"key": "a"}, {"key": "b"}], 7, 2, 0))
        self.assertTrue(page.has_more)
        self.assertEqual(len(conn.executed), 1)
        sql, params = conn.executed[0]
        self.assertEqual(params, {"x": 1, "_limit": 2, "_offset": 0})  # limit/offset are bound, not interpolated
        self.assertIn("ORDER BY p.key ASC LIMIT :_limit OFFSET :_offset", sql)

    async def test_last_page_has_no_more(self):
        conn = conn_with([{"key": "g", "_total": 7}])
        page = await fetch_page(conn, "SELECT 1", {}, order_by="key", limit=5, offset=6)
        self.assertFalse(page.has_more)

    async def test_empty_first_page_means_zero_total(self):
        conn = conn_with([])
        page = await fetch_page(conn, "SELECT 1", {}, order_by="key", limit=5, offset=0)
        self.assertEqual((page.items, page.total, page.has_more), ([], 0, False))
        self.assertEqual(len(conn.executed), 1)

    async def test_offset_past_end_falls_back_to_count(self):
        conn = conn_with([], count=7)
        page = await fetch_page(conn, "SELECT 1", {}, order_by="key", limit=5, offset=50)
        self.assertEqual((page.items, page.total, page.has_more), ([], 7, False))
        self.assertEqual(len(conn.executed), 2)

    async def test_rejects_bad_arguments_before_touching_the_database(self):
        conn = conn_with([])
        for kwargs in ({"limit": 0, "offset": 0}, {"limit": 1, "offset": -1}):
            with self.assertRaises(ValueError):
                await fetch_page(conn, "SELECT 1", {}, order_by="key", **kwargs)
        with self.assertRaises(ValueError):
            await fetch_page(conn, "SELECT 1", {}, order_by="key; DROP TABLE t", limit=1, offset=0)
        with self.assertRaises(ValueError):
            await fetch_page(conn, "DELETE FROM t", {}, order_by="key", limit=1, offset=0)
        self.assertEqual(conn.executed, [])


if __name__ == "__main__":
    unittest.main()
