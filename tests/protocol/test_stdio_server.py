"""Protocol tests: spawn the real server as a subprocess and talk to it over stdio.

No database is needed: DATABASE_URL points at a closed local port, which is itself a useful test of the
failure path (fast, clean, no leaked connection details).
"""

import json
import os
import subprocess
import sys
import time
import unittest

from mcp import Client, StdioServerParameters

from asset_accounting_mcp.tools import get_asset, portfolio, search

PASSWORD = "T3stPassw0rdZ"
ENV = {
    "ASSET_MCP_ENV_FILE": "",  # never read the developer's real .env
    "DATABASE_URL": f"postgresql+asyncpg://reader:{PASSWORD}@127.0.0.1:1/testdb",
    "DB_SSL_MODE": "disable",
    "DB_MAX_RETRIES": "1",
    "DB_RETRY_BASE_DELAY_MS": "10",
    "DB_RETRY_MAX_DELAY_MS": "20",
    "DB_CONNECT_TIMEOUT_S": "2",
}
PLANNED_TOOLS = sorted([portfolio.NAME, search.NAME, get_asset.NAME])  # PLAN 5: exactly these three
MODERN = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}


def params() -> StdioServerParameters:
    return StdioServerParameters(command=sys.executable, args=["-m", "asset_accounting_mcp"], env=ENV)


class TestListTools(unittest.IsolatedAsyncioTestCase):
    async def test_lists_exactly_the_planned_tools_with_full_metadata(self):
        async with Client(params()) as client:
            self.assertEqual(client.protocol_version, "2026-07-28")
            self.assertEqual(client.server_info.name, "asset-accounting-mcp")
            result = await client.list_tools()
        self.assertEqual(sorted(t.name for t in result.tools), PLANNED_TOOLS)
        tool = next(t for t in result.tools if t.name == portfolio.NAME)
        self.assertEqual(tool.title, "Get Portfolio Summary")
        self.assertIn("group_by='cost_center'", tool.description)
        a = tool.annotations
        self.assertEqual((a.read_only_hint, a.destructive_hint, a.idempotent_hint, a.open_world_hint), (True, False, True, False))
        props = tool.input_schema["properties"]
        self.assertEqual(set(props), {"group_by", "status", "cost_center", "sort_by", "limit", "offset"})
        self.assertEqual(props["limit"]["maximum"], 100)
        self.assertEqual(props["group_by"]["enum"], ["none", "status", "cost_center"])
        self.assertEqual(tool.output_schema["properties"]["totals"]["$ref"], "#/$defs/Totals")

    async def test_list_result_carries_cache_hints(self):
        async with Client(params()) as client:
            result = await client.list_tools()
        self.assertEqual((result.ttl_ms, result.cache_scope), (3_600_000, "private"))


class TestCallTool(unittest.IsolatedAsyncioTestCase):
    async def test_database_down_is_a_clean_actionable_tool_error_without_leaks(self):
        started = time.monotonic()
        async with Client(params()) as client:
            result = await client.call_tool(portfolio.NAME, {})
        elapsed = time.monotonic() - started
        self.assertTrue(result.is_error)
        text = result.content[0].text
        self.assertIn("did not respond", text)
        self.assertIn("Retry", text)
        for leak in ("127.0.0.1", PASSWORD, "testdb", "asyncpg", "Traceback", "OSError", "SELECT"):
            self.assertNotIn(leak, text)
        self.assertLess(elapsed, 15, "must fail fast, not hang")

    async def test_invalid_input_is_a_tool_error_naming_the_field(self):
        async with Client(params()) as client:
            for args, field in (({"group_by": "bogus"}, "group_by"), ({"limit": 0}, "limit"),
                                ({"limit": 101}, "limit"), ({"offset": -1}, "offset"), ({"status": "Lost"}, "status")):
                with self.subTest(args=args):
                    result = await client.call_tool(portfolio.NAME, args)
                    self.assertTrue(result.is_error)
                    self.assertIn(field, result.content[0].text)
                    # real entry point: the pydantic documentation-URL line is suppressed (set in the package __init__)
                    self.assertNotIn("errors.pydantic.dev", result.content[0].text)

    async def test_misspelled_argument_is_rejected_not_ignored(self):
        async with Client(params()) as client:
            result = await client.call_tool(portfolio.NAME, {"costcenter": "CC-1"})
        self.assertTrue(result.is_error)
        self.assertIn("costcenter", result.content[0].text)

    async def test_unknown_tool_is_an_error(self):
        async with Client(params()) as client:
            result = await client.call_tool("drop_everything", {})
        self.assertTrue(result.is_error)


class TestRawWire(unittest.TestCase):
    """Bypass the SDK client: look at the bytes the server actually writes."""

    def _spawn(self):
        env = {**os.environ, **ENV}
        return subprocess.Popen(
            [sys.executable, "-m", "asset_accounting_mcp"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
        )

    def test_stdout_carries_only_json_rpc_and_stderr_carries_logs(self):
        proc = self._spawn()
        try:
            request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": MODERN}}
            out, err = proc.communicate(json.dumps(request) + "\n", timeout=30)  # closing stdin ends the server
        finally:
            proc.kill()
        lines = [l for l in out.splitlines() if l.strip()]
        self.assertGreaterEqual(len(lines), 1, f"no reply on stdout; stderr was: {err[-500:]}")
        for line in lines:
            msg = json.loads(line)  # raises if anything non-JSON was written to stdout
            self.assertEqual(msg["jsonrpc"], "2.0")
        reply = next(json.loads(l) for l in lines if json.loads(l).get("id") == 1)
        self.assertEqual(sorted(t["name"] for t in reply["result"]["tools"]), PLANNED_TOOLS)
        self.assertEqual(reply["result"]["resultType"], "complete")
        self.assertIn("starting asset-accounting-mcp", err)
        self.assertNotIn(PASSWORD, out + err)

    def test_bad_config_exits_2_with_a_readable_stderr_message_and_empty_stdout(self):
        env = {**os.environ, "ASSET_MCP_ENV_FILE": "", "DATABASE_URL": f"postgresql://u:{PASSWORD}@h/db", "DB_POOL_SIZE": "nope"}
        done = subprocess.run([sys.executable, "-m", "asset_accounting_mcp"], check=False, capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(done.returncode, 2)
        self.assertEqual(done.stdout, "")
        self.assertIn("Invalid configuration (2 problems)", done.stderr)
        self.assertIn("DATABASE_URL: scheme must be", done.stderr)
        self.assertIn("DB_POOL_SIZE", done.stderr)
        self.assertNotIn(PASSWORD, done.stderr)

    def test_check_config_ok_exits_0(self):
        env = {**os.environ, **ENV}
        done = subprocess.run([sys.executable, "-m", "asset_accounting_mcp", "--check-config"], check=False, capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual((done.returncode, done.stdout), (0, ""))
        self.assertIn("configuration ok", done.stderr)


if __name__ == "__main__":
    unittest.main()
