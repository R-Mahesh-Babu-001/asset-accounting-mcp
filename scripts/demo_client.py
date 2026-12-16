"""Connect a real MCP client to the server over stdio and show the actual list/call output.

    uv run python scripts/demo_client.py

The client is the official SDK client (`mcp.Client`) launching `python -m asset_accounting_mcp` as a subprocess,
so this exercises the real transport and the real wire protocol (not an in-memory shortcut).
"""

from __future__ import annotations

import asyncio
import json
import sys

from mcp import Client, StdioServerParameters

from asset_accounting_mcp.tools import portfolio


def show(title: str, value: object) -> None:
    print(f"\n===== {title} =====")
    print(json.dumps(value, indent=2, ensure_ascii=False, default=str))


async def main() -> int:
    params = StdioServerParameters(command=sys.executable, args=["-m", "asset_accounting_mcp"])
    async with Client(params) as client:
        show(
            "connection",
            {
                "protocol_version": client.protocol_version,
                "server_info": client.server_info.model_dump(mode="json", by_alias=True),
                "instructions": client.instructions,
            },
        )
        tools = await client.list_tools()
        show("list_tools", tools.model_dump(mode="json", by_alias=True, exclude_none=True))

        for label, args in [
            ("call get_portfolio_summary {} (overall totals)", {}),
            ("call get_portfolio_summary group_by=status", {"group_by": "status"}),
            ("call get_portfolio_summary group_by=cost_center sort_by=net_book_value limit=2", {"group_by": "cost_center", "sort_by": "net_book_value", "limit": 2}),
            ("call get_portfolio_summary status=Retired (filtered totals)", {"status": "Retired"}),
            ("call get_portfolio_summary cost_center=NO-SUCH-CC (empty result + hint)", {"cost_center": "NO-SUCH-CC"}),
            ("call get_portfolio_summary group_by=bogus (invalid input)", {"group_by": "bogus"}),
        ]:
            result = await client.call_tool(portfolio.NAME, args)
            show(label, result.model_dump(mode="json", by_alias=True, exclude_none=True))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
