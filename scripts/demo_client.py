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

from asset_accounting_mcp.tools import get_asset, portfolio, search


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

        calls = [
            (portfolio.NAME, "overall totals", {}),
            (portfolio.NAME, "by cost center, top 3 by net book value", {"group_by": "cost_center", "sort_by": "net_book_value", "limit": 3}),
            (portfolio.NAME, "unknown cost center -> zeros + hint", {"cost_center": "NO-SUCH-CC"}),
            (search.NAME, "top 2 by net book value (concise)", {"sort_by": "net_book_value", "limit": 2}),
            (search.NAME, "Retired assets, 1 per page, detailed", {"status": "Retired", "limit": 1, "response_format": "detailed"}),
            (search.NAME, "zero matches -> empty page + hint", {"search_text": "zzzz-no-such-text"}),
            (get_asset.NAME, "by id", {"id": 831}),
            (get_asset.NAME, "by excel_row", {"excel_row": 4}),
            (get_asset.NAME, "unknown id -> found=false + hint", {"id": 999999}),
            (get_asset.NAME, "both identifiers -> tool error", {"id": 1, "excel_row": 2}),
            (search.NAME, "misspelled argument -> tool error", {"costcenter": "1110"}),
            (portfolio.NAME, "invalid enum -> tool error", {"group_by": "bogus"}),
        ]
        for tool, label, args in calls:
            result = await client.call_tool(tool, args)
            show(f"{tool} {json.dumps(args)}  # {label}", result.model_dump(mode="json", by_alias=True, exclude_none=True))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
