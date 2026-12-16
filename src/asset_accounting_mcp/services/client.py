"""The one shared database client.

Every read goes through ``ReadOnlyDatabase.read``:

* **read-only by construction** - the transaction is opened ``READ ONLY`` (SQLAlchemy ``postgresql_readonly``
  execution option, no extra round trip) and the class exposes no write method;
* **timeouts** - connect timeout, pool wait, server-side ``statement_timeout`` and an overall deadline;
* **bounded retries with backoff** - transient failures only, never for a non-idempotent operation;
* **rate limiting** - a concurrency cap; callers past it wait up to ``pool_timeout`` and then get
  ``DatabaseBusy``. Pooler saturation reported by the server is classified the same way;
* **pagination** - see ``pagination.fetch_page`` (also exposed as ``fetch_page`` here).
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any, TypeVar

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from ..config import Settings
from ..utils.errors import (
    AppError,
    DatabaseAuthError,
    DatabaseBusy,
    DatabaseQueryError,
    DatabaseTimeout,
    DatabaseUnavailable,
)
from .engine import create_engine
from .guard import run_select
from .pagination import Page, fetch_page
from .retry import RetryPolicy, call_with_retry

T = TypeVar("T")
logger = logging.getLogger("asset_accounting_mcp.db")

# SQLSTATE classes/codes (https://www.postgresql.org/docs/current/errcodes-appendix.html)
_QUERY_CANCELED = "57014"
_SHUTDOWN = {"57P01", "57P02", "57P03", "57P04"}
_RETRY_LATER = {"40001", "40P01"}  # serialization failure, deadlock detected
# Wording differs between Postgres, PgBouncer and Supavisor and changes between releases. These are matched
# case-insensitively as substrings; the list is best-effort and NOT yet verified against a saturated live pooler.
_POOLER_FULL_MARKERS = (
    "max client connections reached",
    "max clients reached",
    "maxclientsin",
    "max_client_conn",
    "emaxconnsession",
    "too many clients",
    "remaining connection slots",
)


def sqlstate_of(exc: BaseException) -> str | None:
    """Best-effort SQLSTATE from a SQLAlchemy/asyncpg exception chain."""
    orig = getattr(exc, "orig", None)
    for candidate in (exc, orig, getattr(orig, "__cause__", None), getattr(exc, "__cause__", None)):
        for attr in ("sqlstate", "pgcode"):
            value = getattr(candidate, attr, None)
            if isinstance(value, str) and value:
                return value
    return None


def classify(exc: BaseException, settings: Settings) -> AppError | None:
    """Map a driver/SQLAlchemy exception to an ``AppError``; ``None`` means "not a database failure"."""
    if isinstance(exc, AppError):
        return exc
    if isinstance(exc, PoolTimeoutError):  # no pooled connection became free in time
        return DatabaseBusy()
    state = sqlstate_of(exc)
    if state:
        if state == _QUERY_CANCELED:
            return DatabaseTimeout(settings.db_statement_timeout_ms / 1000)
        if state.startswith("28"):
            return DatabaseAuthError()
        if state.startswith("53") or state in _RETRY_LATER:  # insufficient resources / too many connections
            return DatabaseBusy()
        if state.startswith("08") or state in _SHUTDOWN:
            return DatabaseUnavailable()
        return DatabaseQueryError()
    if any(marker in str(exc).lower() for marker in _POOLER_FULL_MARKERS):
        return DatabaseBusy()
    if isinstance(exc, (TimeoutError, OSError)):  # connect timeout, refused, DNS failure, TLS failure
        return DatabaseUnavailable(settings.db_connect_timeout_s)
    if isinstance(exc, DBAPIError) and exc.connection_invalidated:
        return DatabaseUnavailable()
    if isinstance(exc, SQLAlchemyError):
        return DatabaseQueryError()
    return None


class ReadOnlyDatabase:
    """Shared read-only Postgres client. Construct once per process."""

    def __init__(
        self,
        engine: AsyncEngine,
        settings: Settings,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rand: Callable[[], float] = random.random,
    ) -> None:
        self._engine = engine
        self._settings = settings
        self._sleep = sleep
        self._rand = rand
        self._policy = RetryPolicy(
            max_retries=settings.db_max_retries,
            base_delay_s=settings.db_retry_base_delay_ms / 1000,
            max_delay_s=settings.db_retry_max_delay_ms / 1000,
        )
        self._slots = asyncio.Semaphore(settings.db_max_concurrency)

    @classmethod
    def from_settings(cls, settings: Settings) -> ReadOnlyDatabase:
        return cls(create_engine(settings), settings)

    async def aclose(self) -> None:
        await self._engine.dispose()

    # -- public API -----------------------------------------------------------------------------

    async def read(self, work: Callable[[AsyncConnection], Awaitable[T]], *, idempotent: bool = True) -> T:
        """Run ``work`` inside one READ ONLY transaction (so several statements share a snapshot).

        ``work`` may be called more than once if a transient error forces a retry, so it must have no side
        effects outside the connection it is given. ``idempotent=False`` disables retries entirely.
        """
        try:
            async with asyncio.timeout(self._settings.db_total_timeout_s):
                return await call_with_retry(
                    lambda: self._attempt(work),
                    policy=self._policy,
                    idempotent=idempotent,
                    sleep=self._sleep,
                    rand=self._rand,
                )
        except TimeoutError as exc:  # only the overall deadline can escape _attempt unclassified
            raise DatabaseUnavailable(self._settings.db_total_timeout_s) from exc

    async def fetch_all(self, sql: str, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        return await self.read(lambda conn: run_select(conn, sql, params))

    async def fetch_page(
        self,
        select_sql: str,
        params: Mapping[str, Any] | None = None,
        *,
        order_by: str,
        limit: int,
        offset: int,
    ) -> Page:
        return await self.read(
            lambda conn: fetch_page(conn, select_sql, params, order_by=order_by, limit=limit, offset=offset)
        )

    # -- internals ------------------------------------------------------------------------------

    @asynccontextmanager
    async def _slot(self) -> AsyncIterator[None]:
        try:
            await asyncio.wait_for(self._slots.acquire(), self._settings.db_pool_timeout_s)
        except TimeoutError as exc:
            raise DatabaseBusy() from exc
        try:
            yield
        finally:
            self._slots.release()

    async def _attempt(self, work: Callable[[AsyncConnection], Awaitable[T]]) -> T:
        started = time.monotonic()
        async with self._slot():
            try:
                async with self._engine.connect() as conn:
                    conn = await conn.execution_options(postgresql_readonly=True)
                    async with conn.begin():
                        # Startup server_settings are ignored by the pooler, so set the limit per transaction.
                        await conn.execute(
                            text(f"SET LOCAL statement_timeout = {int(self._settings.db_statement_timeout_ms)}")
                        )
                        result = await work(conn)
                logger.debug("read transaction ok in %.0f ms", (time.monotonic() - started) * 1000)
                return result
            except AppError:
                raise
            except Exception as exc:
                mapped = classify(exc, self._settings)
                if mapped is None:
                    raise  # not a database failure: a bug; let it surface as an internal error
                logger.warning(
                    "database call failed after %.0f ms: %s (%s, sqlstate=%s)",
                    (time.monotonic() - started) * 1000,
                    mapped.code,
                    type(exc).__name__,
                    sqlstate_of(exc),
                )
                raise mapped from exc
