"""Shared fakes: a fake async engine/connection so the real ReadOnlyDatabase logic runs without a database."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any

from asset_accounting_mcp.config import Settings

BASE_ENV = {"DATABASE_URL": "postgresql+asyncpg://reader:hunter2pw@db.example.test:5432/postgres"}


def make_settings(**overrides: Any) -> Settings:
    """Valid Settings; ``overrides`` replace fields afterwards (bypassing range validation, for fast tests)."""
    return dataclasses.replace(Settings.from_env(dict(BASE_ENV)), **overrides)


class FakeResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> FakeResult:
        return self

    def all(self) -> list[dict[str, Any]]:
        return self._rows


class FakeConn:
    """Records every statement. ``script(sql, params)`` returns rows or raises."""

    def __init__(self, script: Callable[[str, dict[str, Any]], list[dict[str, Any]]]) -> None:
        self.script = script
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self.options: dict[str, Any] = {}
        self.transactions = 0

    async def execution_options(self, **options: Any) -> FakeConn:
        self.options.update(options)
        return self

    @asynccontextmanager
    async def begin(self):
        self.transactions += 1
        yield self

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> FakeResult:
        sql = str(statement)
        self.executed.append((sql, dict(params or {})))
        return FakeResult(self.script(sql, dict(params or {})))


class FakeEngine:
    """``connect_errors`` are raised (in order) by successive ``connect()`` calls before one succeeds."""

    def __init__(self, script=lambda sql, params: [], connect_errors: list[BaseException] | None = None) -> None:
        self.script = script
        self.connect_errors = list(connect_errors or [])
        self.connect_calls = 0
        self.conns: list[FakeConn] = []
        self.disposed = False

    @asynccontextmanager
    async def connect(self):
        self.connect_calls += 1
        if self.connect_errors:
            raise self.connect_errors.pop(0)
        conn = FakeConn(self.script)
        self.conns.append(conn)
        yield conn

    async def dispose(self) -> None:
        self.disposed = True


class PgError(Exception):
    """Stand-in for an asyncpg exception: carries a SQLSTATE."""

    def __init__(self, sqlstate: str, message: str = "boom") -> None:
        super().__init__(message)
        self.sqlstate = sqlstate


class Sleeps:
    """Injectable ``sleep`` that records delays instead of waiting."""

    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)


def make_server(script=lambda sql, params: [], **settings_overrides):
    """An in-process MCPServer wired to a fake engine. Returns (server, engine). Test use only."""
    from asset_accounting_mcp.server import build_server
    from asset_accounting_mcp.services.client import ReadOnlyDatabase

    settings = make_settings(**settings_overrides)
    engine = FakeEngine(script)
    return build_server(settings, ReadOnlyDatabase(engine, settings)), engine
