"""Server setup: build the MCPServer and wire it to the database client."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from mcp.server import MCPServer
from mcp.server.caching import CacheHint

from . import __version__
from .config import Settings
from .services.client import ReadOnlyDatabase
from .services.repository import AssetRepository
from .tools import register_all

INSTRUCTIONS = (
    "Read-only access to a fixed-asset register (one table of asset records). "
    "Start with get_portfolio_summary for totals and breakdowns by status or cost center. "
    "Money values are exact decimal strings; the data has no currency column."
)

# The tool list is static for the life of the process, so clients may cache it for an hour.
# "private": the response is only reusable within the authorization context that produced it.
_STATIC_LIST = CacheHint(ttl_ms=3_600_000, scope="private")


def build_server(settings: Settings, database: ReadOnlyDatabase | None = None) -> MCPServer:
    """Create the server. ``database`` is injectable for tests; by default one is built from ``settings``."""
    db = database or ReadOnlyDatabase.from_settings(settings)  # opens no connection until first use
    repo = AssetRepository(db)

    @asynccontextmanager
    async def lifespan(_server: MCPServer) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await db.aclose()

    server = MCPServer(
        name=settings.mcp_server_name,
        title="Asset Accounting",
        instructions=INSTRUCTIONS,
        version=__version__,
        lifespan=lifespan,
        log_level=settings.log_level,  # type: ignore[arg-type]  # validated against the same set in config
        cache_hints={"tools/list": _STATIC_LIST, "server/discover": _STATIC_LIST},
    )
    register_all(server, repo, max_results=settings.max_results)
    return server
