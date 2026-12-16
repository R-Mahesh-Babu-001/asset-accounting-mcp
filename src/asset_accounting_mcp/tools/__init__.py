"""MCP tools. Each module exposes ``register(server, repo, ...)``."""

from __future__ import annotations

from mcp.server import MCPServer

from ..services.repository import AssetRepository
from . import get_asset, portfolio, search


def register_all(server: MCPServer, repo: AssetRepository, *, max_results: int) -> None:
    portfolio.register(server, repo, max_results=max_results)
    search.register(server, repo, max_results=max_results)
    get_asset.register(server, repo)
