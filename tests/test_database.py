"""Unit tests for the database layer and read-only transaction guards."""

from __future__ import annotations

import os
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

from sqlalchemy.exc import OperationalError

import database
from config import Settings


class TestDatabaseLayer(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self) -> None:
        database._engine = None
        database._active_settings = None

    def test_missing_database_url_raises_configuration_error(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings.from_env(load_env_file=False)
            with self.assertRaises(database.DatabaseConfigurationError):
                database.init_engine(settings)

    async def test_execute_query_sets_read_only_and_timeout(self) -> None:
        executed_sql: list[str] = []

        mock_mappings = MagicMock()
        mock_mappings.all.return_value = [{"total_records": 996}]
        mock_result = MagicMock()
        mock_result.mappings.return_value = mock_mappings

        mock_conn = AsyncMock()

        async def fake_execute(stmt, params=None):
            executed_sql.append(str(stmt))
            return mock_result

        mock_conn.execute.side_effect = fake_execute

        @asynccontextmanager
        async def fake_begin():
            yield mock_conn

        mock_engine = MagicMock()
        mock_engine.begin = fake_begin

        database._engine = mock_engine
        database._active_settings = Settings(
            database_url="postgresql+asyncpg://u:p@localhost:5432/db",
            mcp_server_name="test",
            mcp_auth_token="",
            mcp_transport="stdio",
            host="127.0.0.1",
            port=8000,
            db_pool_size=1,
            db_max_overflow=0,
            db_statement_timeout_ms=7500,
            db_ssl_mode="disable",
            max_results=100,
            log_level="INFO",
        )

        rows = await database.execute_query("SELECT COUNT(*) AS total_records FROM public.asset_accounting_records")
        self.assertEqual(rows, [{"total_records": 996}])
        self.assertEqual(executed_sql[0], "SET TRANSACTION READ ONLY")
        self.assertEqual(executed_sql[1], "SET LOCAL statement_timeout = 7500")
        self.assertIn("SELECT COUNT(*)", executed_sql[2])

    async def test_execute_query_masks_sqlalchemy_errors(self) -> None:
        @asynccontextmanager
        async def failing_begin():
            raise OperationalError("SELECT 1", {}, Exception("secret-password-leak"))
            yield  # pragma: no cover

        mock_engine = MagicMock()
        mock_engine.begin = failing_begin
        database._engine = mock_engine

        with self.assertRaises(database.DatabaseError) as ctx:
            await database.execute_query("SELECT 1")
        self.assertNotIn("secret-password-leak", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
