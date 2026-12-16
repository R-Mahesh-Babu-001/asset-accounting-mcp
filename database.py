"""Async PostgreSQL database layer with strict read-only transaction guards."""

from __future__ import annotations

import logging
import ssl
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from config import Settings

logger = logging.getLogger("asset_accounting_mcp.database")


class DatabaseError(RuntimeError):
    """Safe database error that never exposes connection credentials."""


class DatabaseConfigurationError(DatabaseError):
    """Raised when required database configuration is missing or invalid."""


_engine: AsyncEngine | None = None
_active_settings: Settings | None = None


def _build_connect_args(settings: Settings) -> dict[str, Any]:
    connect_args: dict[str, Any] = {
        # Disable asyncpg statement cache for compatibility with Supabase/PgBouncer poolers.
        "statement_cache_size": 0,
    }
    if settings.db_ssl_mode != "disable":
        if settings.db_ssl_ca_file and settings.db_ssl_mode in ("verify-ca", "verify-full"):
            ssl_ctx = ssl.create_default_context(cafile=settings.db_ssl_ca_file)
            ssl_ctx.check_hostname = settings.db_ssl_mode == "verify-full"
            ssl_ctx.verify_mode = ssl.CERT_REQUIRED
            connect_args["ssl"] = ssl_ctx
        else:
            connect_args["ssl"] = settings.db_ssl_mode
    return connect_args


def init_engine(settings: Settings | None = None) -> AsyncEngine:
    """Initialize (or return) the singleton SQLAlchemy async engine."""
    global _engine, _active_settings

    if _engine is not None:
        return _engine

    resolved = settings or Settings.from_env()
    if not resolved.database_url:
        raise DatabaseConfigurationError(
            "DATABASE_URL is not configured. Set DATABASE_URL in your environment or .env file."
        )

    _active_settings = resolved
    _engine = create_async_engine(
        resolved.database_url,
        pool_size=resolved.db_pool_size,
        max_overflow=resolved.db_max_overflow,
        pool_pre_ping=True,
        pool_recycle=300,
        connect_args=_build_connect_args(resolved),
    )
    logger.info(
        "Initialized async database engine (pool_size=%d, max_overflow=%d, timeout_ms=%d)",
        resolved.db_pool_size,
        resolved.db_max_overflow,
        resolved.db_statement_timeout_ms,
    )
    return _engine


def get_engine() -> AsyncEngine:
    """Return the active async engine, initializing it lazily if needed."""
    return _engine if _engine is not None else init_engine()


async def dispose_engine() -> None:
    """Dispose the active async engine and release pooled connections."""
    global _engine, _active_settings
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _active_settings = None
        logger.info("Disposed async database engine")


async def execute_query(query: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Execute a fixed, parameterised SELECT query in a read-only transaction with timeout."""
    engine = get_engine()
    timeout_ms = _active_settings.db_statement_timeout_ms if _active_settings else 10000

    try:
        async with engine.begin() as connection:
            await connection.execute(text("SET TRANSACTION READ ONLY"))
            await connection.execute(text(f"SET LOCAL statement_timeout = {int(timeout_ms)}"))
            result = await connection.execute(text(query), params or {})
            return [dict(row) for row in result.mappings().all()]
    except DatabaseError:
        raise
    except SQLAlchemyError as exc:
        logger.exception("Database query failed: %s", exc.__class__.__name__)
        raise DatabaseError("Database query failed. Check server logs for details.") from exc
    except OSError as exc:
        logger.exception("Database network/connection error: %s", exc.__class__.__name__)
        raise DatabaseError("Unable to reach the database. Check network connectivity and DATABASE_URL.") from exc


async def check_database_connection() -> int:
    """Verify database connectivity and return the total visible asset record count."""
    rows = await execute_query(
        """
        SELECT COUNT(*) AS total_records
        FROM public.asset_accounting_records
        """
    )
    return int(rows[0]["total_records"])
