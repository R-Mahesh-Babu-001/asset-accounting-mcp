"""SQLAlchemy async engine construction."""

from __future__ import annotations

import ssl

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from ..config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    """Build the engine. No connection is opened until the first query.

    Notes (measured against the Supabase pooler, see the PR description):
    * ``statement_cache_size=0`` keeps asyncpg compatible with pooled (PgBouncer-style) connections.
    * Startup ``server_settings`` (statement_timeout, application_name) are **ignored by Supavisor**, so the
      statement timeout is applied per transaction with ``SET LOCAL`` in ``ReadOnlyDatabase``.
    * ``pool_pre_ping`` is off: it costs an extra round trip per call. A stale connection fails on first use,
      is invalidated by SQLAlchemy, and the call is retried on a fresh one (``DatabaseUnavailable`` is retryable).
    * ``command_timeout`` is a client-side backstop slightly above the server-side statement timeout.
    """
    connect_args: dict[str, object] = {
        "timeout": settings.db_connect_timeout_s,
        "command_timeout": settings.db_statement_timeout_ms / 1000 + 5,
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
    return create_async_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_s,
        pool_recycle=300,
        pool_pre_ping=False,
        connect_args=connect_args,
    )
