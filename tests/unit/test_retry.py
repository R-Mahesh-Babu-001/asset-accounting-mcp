import unittest

from asset_accounting_mcp.services.retry import RetryPolicy, call_with_retry
from asset_accounting_mcp.utils.errors import DatabaseBusy, DatabaseQueryError, DatabaseUnavailable
from tests.unit.helpers import Sleeps

POLICY = RetryPolicy(max_retries=2, base_delay_s=0.2, max_delay_s=1.0)


class Flaky:
    def __init__(self, *errors):
        self.errors = list(errors)
        self.calls = 0

    async def __call__(self):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return "ok"


class TestBackoff(unittest.TestCase):
    def test_bounds_and_growth(self):
        lo = [POLICY.backoff(i, rand=lambda: 0.0) for i in range(5)]
        hi = [POLICY.backoff(i, rand=lambda: 1.0) for i in range(5)]
        self.assertEqual(lo, [0.1, 0.2, 0.4, 0.5, 0.5])  # half of the capped ceiling
        self.assertEqual(hi, [0.2, 0.4, 0.8, 1.0, 1.0])  # capped at max_delay_s
        self.assertTrue(all(d > 0 for d in lo), "never retries instantly")


class TestCallWithRetry(unittest.IsolatedAsyncioTestCase):
    async def test_retries_transient_errors_then_succeeds(self):
        op, sleeps = Flaky(DatabaseUnavailable(), DatabaseBusy()), Sleeps()
        self.assertEqual(await call_with_retry(op, policy=POLICY, idempotent=True, sleep=sleeps, rand=lambda: 0.0), "ok")
        self.assertEqual((op.calls, sleeps.delays), (3, [0.1, 0.2]))

    async def test_gives_up_after_max_retries(self):
        op, sleeps = Flaky(*[DatabaseUnavailable() for _ in range(10)]), Sleeps()
        with self.assertRaises(DatabaseUnavailable):
            await call_with_retry(op, policy=POLICY, idempotent=True, sleep=sleeps)
        self.assertEqual(op.calls, 3)  # 1 attempt + 2 retries
        self.assertEqual(len(sleeps.delays), 2)

    async def test_non_retryable_error_surfaces_immediately(self):
        op, sleeps = Flaky(DatabaseQueryError()), Sleeps()
        with self.assertRaises(DatabaseQueryError):
            await call_with_retry(op, policy=POLICY, idempotent=True, sleep=sleeps)
        self.assertEqual((op.calls, sleeps.delays), (1, []))

    async def test_non_idempotent_operation_is_never_retried(self):
        for error in (DatabaseUnavailable(), DatabaseBusy()):  # even errors that are normally retryable
            op, sleeps = Flaky(error), Sleeps()
            with self.assertRaises(type(error)):
                await call_with_retry(op, policy=POLICY, idempotent=False, sleep=sleeps)
            self.assertEqual((op.calls, sleeps.delays), (1, []))

    async def test_server_retry_after_is_respected(self):
        op, sleeps = Flaky(DatabaseBusy(retry_after_s=3.0)), Sleeps()
        await call_with_retry(op, policy=POLICY, idempotent=True, sleep=sleeps, rand=lambda: 0.0)
        self.assertEqual(sleeps.delays, [3.0])

    async def test_unexpected_exceptions_are_not_swallowed_or_retried(self):
        op = Flaky(ValueError("bug"))
        with self.assertRaises(ValueError):
            await call_with_retry(op, policy=POLICY, idempotent=True, sleep=Sleeps())
        self.assertEqual(op.calls, 1)


if __name__ == "__main__":
    unittest.main()
