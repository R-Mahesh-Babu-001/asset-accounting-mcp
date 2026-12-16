"""Unit tests for config and serialization helpers."""

from __future__ import annotations

import os
import unittest
from datetime import date, datetime, time, timezone
from decimal import Decimal
from unittest.mock import patch
from uuid import UUID

from config import Settings
from serialization import escape_like, format_monetary, serialize_rows, serialize_value


class TestConfig(unittest.TestCase):
    def test_defaults_stdio_without_port(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            s = Settings.from_env(load_env_file=False)
            self.assertEqual(s.mcp_transport, "stdio")
            self.assertEqual(s.host, "127.0.0.1")
            self.assertFalse(s.require_https)
            self.assertEqual(s.mcp_server_name, "asset-accounting-mcp")
            self.assertEqual(s.db_pool_size, 1)
            self.assertEqual(s.db_max_overflow, 0)
            self.assertEqual(s.db_statement_timeout_ms, 10000)
            self.assertEqual(s.max_results, 100)

    def test_auto_detects_http_when_port_is_set(self) -> None:
        with patch.dict(os.environ, {"PORT": "10000"}, clear=True):
            s = Settings.from_env(load_env_file=False)
            self.assertEqual(s.mcp_transport, "http")
            self.assertEqual(s.port, 10000)

    def test_explicit_transport_overrides_port(self) -> None:
        with patch.dict(os.environ, {"PORT": "8000", "MCP_TRANSPORT": "stdio"}, clear=True):
            s = Settings.from_env(load_env_file=False)
            self.assertEqual(s.mcp_transport, "stdio")

    def test_invalid_transport_raises(self) -> None:
        with patch.dict(os.environ, {"MCP_TRANSPORT": "grpc"}, clear=True):
            with self.assertRaises(ValueError):
                Settings.from_env(load_env_file=False)

    def test_invalid_integer_raises(self) -> None:
        with patch.dict(os.environ, {"MAX_RESULTS": "abc"}, clear=True):
            with self.assertRaises(ValueError):
                Settings.from_env(load_env_file=False)

    def test_non_loopback_host_enables_require_https_by_default(self) -> None:
        with patch.dict(os.environ, {"HOST": "0.0.0.0"}, clear=True):
            s = Settings.from_env(load_env_file=False)
            self.assertTrue(s.require_https)

    def test_allowed_origins_parsed(self) -> None:
        with patch.dict(os.environ, {"ALLOWED_ORIGINS": "https://a.example, https://b.example"}, clear=True):
            s = Settings.from_env(load_env_file=False)
            self.assertEqual(s.allowed_origins, ("https://a.example", "https://b.example"))


class TestSerialization(unittest.TestCase):
    def test_serialize_value_handles_all_db_types(self) -> None:
        uid = UUID("12345678-1234-5678-1234-567812345678")
        dt = datetime(2023, 1, 31, 12, 30, 0, tzinfo=timezone.utc)
        d = date(2023, 1, 31)
        t = time(12, 30, 0)

        self.assertEqual(serialize_value(Decimal("1339456835.45")), "1339456835.45")
        self.assertEqual(serialize_value(dt), "2023-01-31T12:30:00+00:00")
        self.assertEqual(serialize_value(d), "2023-01-31")
        self.assertEqual(serialize_value(t), "12:30:00")
        self.assertEqual(serialize_value(uid), "12345678-1234-5678-1234-567812345678")
        self.assertEqual(serialize_value(b"\xab\xcd"), "abcd")
        self.assertIsNone(serialize_value(None))

    def test_serialize_rows(self) -> None:
        rows = [{"id": 1, "historical_cost": Decimal("10.50"), "cap_date": date(2023, 1, 1)}]
        self.assertEqual(
            serialize_rows(rows),
            [{"id": 1, "historical_cost": "10.50", "cap_date": "2023-01-01"}],
        )

    def test_format_monetary_defaults_none(self) -> None:
        self.assertEqual(format_monetary(None), "0.00")
        self.assertEqual(format_monetary(Decimal("42.10")), "42.10")

    def test_escape_like(self) -> None:
        self.assertEqual(escape_like(r"100%_test\val"), r"100\%\_test\\val")


if __name__ == "__main__":
    unittest.main()
