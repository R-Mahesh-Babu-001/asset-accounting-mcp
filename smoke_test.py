"""Small in-process test: checks tool registration and the Supabase read path."""
import asyncio
from fastmcp import Client
from server import mcp


async def main() -> None:
    async with Client(mcp) as client:
        tools = await client.list_tools()
        print("Available MCP tools:")
        for tool in tools:
            print(f" - {tool.name}")

        print("\nCalling get_asset_summary...")
        result = await client.call_tool("get_asset_summary", {})
        print(result.data)


if __name__ == "__main__":
    asyncio.run(main())
