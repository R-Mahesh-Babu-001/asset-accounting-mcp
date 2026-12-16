import asyncio
import unittest

from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from asset_accounting_mcp.services.client import ReadOnlyDatabase, classify
from asset_accounting_mcp.utils.errors import (
    AppError,
    DatabaseAuthError,
    DatabaseBusy,
    DatabaseQueryError,
    DatabaseTimeout,
    DatabaseUnavailable,
)
from tests.unit.helpers import FakeEngine, PgError, Sleeps, make_settings

LEAKY = ("db.example.test", "hunter2pw", "5432", "SELECT", "asyncpg")


def make_db(engine, **overrides):
    sleeps = Sleeps()
    settings = make_settings(**{"db_total_timeout_s": 5.0, "db_pool_timeout_s": 0.2, **overrides})
    return ReadOnlyDatabase(engine, settings, sleep=sleeps, rand=lambda: 0.0), sleeps


async def one_row(conn):
    await conn.execute("SELECT 1")
    return "done"


class TestClassify(unittest.TestCase):
    def setUp(self):
        self.s = make_settings()

    def test_sqlstate_mapping(self):
        cases = {
            "57014": DatabaseTimeout, "28P01": DatabaseAuthError, "28000": DatabaseAuthError,
            "53300": DatabaseBusy, "53400": DatabaseBusy, "40001": DatabaseBusy, "40P01": DatabaseBusy,
            "08006": DatabaseUnavailable, "57P01": DatabaseUnavailable, "42P01": DatabaseQueryError,
            "22003": DatabaseQueryError,
        }
        for state, expected in cases.items():
            with self.subTest(sqlstate=state):
                self.assertIsInstance(classify(PgError(state), self.s), expected)

    def test_transport_failures_are_unavailable(self):
        for exc in (OSError("refused"), ConnectionResetError(), TimeoutError()):
            self.assertIsInstance(classify(exc, self.s), DatabaseUnavailable)

    def test_pool_and_pooler_saturation_are_busy(self):
        self.assertIsInstance(classify(PoolTimeoutError("QueuePool limit"), self.s), DatabaseBusy)
        self.assertIsInstance(classify(RuntimeError("FATAL: Max client connections reached"), self.s), DatabaseBusy)

    def test_programming_errors_are_not_classified(self):
        self.assertIsNone(classify(ValueError("bug"), self.s))
        self.assertIsNone(classify(KeyError("k"), self.s))

    def test_retryability_flags(self):
        retryable = {DatabaseUnavailable, DatabaseBusy}
        for cls in (DatabaseUnavailable, DatabaseBusy, DatabaseTimeout, DatabaseAuthError, DatabaseQueryError):
            err = cls(1) if cls is DatabaseTimeout else cls()
            self.assertEqual(err.retryable, cls in retryable, cls.__name__)

    def test_user_messages_leak_nothing(self):
        for err in (DatabaseUnavailable(8), DatabaseBusy(), DatabaseTimeout(10), DatabaseAuthError(), DatabaseQueryError()):
            for secret in LEAKY:
                self.assertNotIn(secret, err.user_message)


class TestReadOnlyDatabase(unittest.IsolatedAsyncioTestCase):
    async def test_read_runs_in_one_read_only_transaction_with_statement_timeout(self):
        engine = FakeEngine()
        db, _ = make_db(engine, db_statement_timeout_ms=7_000)
        self.assertEqual(await db.read(one_row), "done")
        (conn,) = engine.conns
        self.assertEqual(conn.options, {"postgresql_readonly": True})
        self.assertEqual(conn.transactions, 1)
        self.assertEqual(conn.executed[0][0], "SET LOCAL statement_timeout = 7000")
        self.assertEqual(len(conn.executed), 2)

    async def test_has_no_write_api(self):
        public = {n for n in dir(ReadOnlyDatabase) if not n.startswith("_")}
        self.assertEqual(public, {"read", "fetch_all", "fetch_page", "aclose", "from_settings"})

    async def test_transient_connect_failure_is_retried_with_backoff(self):
        engine = FakeEngine(connect_errors=[OSError("refused"), OSError("refused")])
        db, sleeps = make_db(engine, db_max_retries=2)
        self.assertEqual(await db.read(one_row), "done")
        self.assertEqual(engine.connect_calls, 3)
        self.assertEqual(len(sleeps.delays), 2)
        self.assertLess(sleeps.delays[0], sleeps.delays[1])

    async def test_retries_are_bounded(self):
        engine = FakeEngine(connect_errors=[OSError("x")] * 10)
        db, sleeps = make_db(engine, db_max_retries=2)
        with self.assertRaises(DatabaseUnavailable) as ctx:
            await db.read(one_row)
        self.assertEqual(engine.connect_calls, 3)
        self.assertIsInstance(ctx.exception.__cause__, OSError)  # raw cause kept for the (redacted) log only

    async def test_non_idempotent_read_is_never_retried(self):
        engine = FakeEngine(connect_errors=[OSError("x")])
        db, sleeps = make_db(engine)
        with self.assertRaises(DatabaseUnavailable):
            await db.read(one_row, idempotent=False)
        self.assertEqual((engine.connect_calls, sleeps.delays), (1, []))

    async def test_statement_timeout_is_not_retried_and_message_is_actionable(self):
        engine = FakeEngine(script=lambda sql, p: (_ for _ in ()).throw(PgError("57014")) if "SELECT 1" in sql else [])
        db, sleeps = make_db(engine, db_statement_timeout_ms=3_000)
        with self.assertRaises(DatabaseTimeout) as ctx:
            await db.read(one_row)
        self.assertEqual((engine.connect_calls, sleeps.delays), (1, []))
        self.assertIn("3 s", ctx.exception.user_message)

    async def test_auth_failure_is_not_retried(self):
        engine = FakeEngine(connect_errors=[PgError("28P01")])
        db, _ = make_db(engine)
        with self.assertRaises(DatabaseAuthError):
            await db.read(one_row)
        self.assertEqual(engine.connect_calls, 1)

    async def test_bugs_are_not_disguised_as_database_errors(self):
        async def broken(conn):
            raise KeyError("bug")
        db, _ = make_db(FakeEngine())
        with self.assertRaises(KeyError):
            await db.read(broken)

    async def test_overall_deadline(self):
        async def hangs(conn):
            await asyncio.sleep(30)
        db, _ = make_db(FakeEngine())
        db._settings = make_settings(db_total_timeout_s=0.05)
        with self.assertRaises(DatabaseUnavailable) as ctx:
            await db.read(hangs)
        self.assertIn("0.05", ctx.exception.user_message)

    async def test_concurrency_cap_returns_busy_instead_of_queueing_forever(self):
        release = asyncio.Event()

        async def holds(conn):
            await release.wait()
            return "first"

        db, _ = make_db(FakeEngine(), db_max_concurrency=1, db_pool_timeout_s=0.05, db_max_retries=0)
        first = asyncio.create_task(db.read(holds))
        await asyncio.sleep(0.01)
        with self.assertRaises(DatabaseBusy):
            await db.read(one_row)
        release.set()
        self.assertEqual(await first, "first")
        self.assertEqual(await db.read(one_row), "done")  # slot was released

    async def test_slot_released_after_error(self):
        db, _ = make_db(FakeEngine(connect_errors=[PgError("42P01")]), db_max_concurrency=1, db_max_retries=0)
        with self.assertRaises(DatabaseQueryError):
            await db.read(one_row)
        self.assertEqual(await db.read(one_row), "done")

    async def test_aclose_disposes_engine(self):
        engine = FakeEngine()
        db, _ = make_db(engine)
        await db.aclose()
        self.assertTrue(engine.disposed)


if __name__ == "__main__":
    unittest.main()
