import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from asset_accounting_mcp import config
from asset_accounting_mcp.config import Settings, load_env_file
from asset_accounting_mcp.utils.errors import ConfigError

URL = "postgresql+asyncpg://reader:Sup3rSecretPw@db.example.test:5432/postgres"


class TestSettings(unittest.TestCase):
    def test_defaults(self):
        s = Settings.from_env({"DATABASE_URL": URL})
        self.assertEqual(
            (s.mcp_server_name, s.log_level, s.max_results, s.db_ssl_mode),
            ("asset-accounting-mcp", "INFO", 100, "require"),
        )
        self.assertEqual((s.db_pool_size, s.db_max_overflow, s.db_max_concurrency), (1, 0, 1))
        self.assertEqual((s.db_max_retries, s.db_statement_timeout_ms, s.db_total_timeout_s), (2, 10_000, 25.0))

    def test_concurrency_defaults_to_pool_capacity(self):
        s = Settings.from_env({"DATABASE_URL": URL, "DB_POOL_SIZE": "3", "DB_MAX_OVERFLOW": "2"})
        self.assertEqual(s.db_max_concurrency, 5)

    def test_all_problems_reported_together(self):
        with self.assertRaises(ConfigError) as ctx:
            Settings.from_env(
                {"DATABASE_URL": URL.replace("+asyncpg", ""), "DB_POOL_SIZE": "abc", "DB_SSL_MODE": "bogus",
                 "LOG_LEVEL": "loud", "DB_STATEMENT_TIMEOUT_MS": "5"}
            )
        names = [p.split(":")[0] for p in ctx.exception.problems]
        self.assertEqual(sorted(names), sorted(["DATABASE_URL", "DB_POOL_SIZE", "DB_SSL_MODE", "LOG_LEVEL", "DB_STATEMENT_TIMEOUT_MS"]))
        self.assertIn("5 problems", ctx.exception.user_message)

    def test_missing_url(self):
        with self.assertRaises(ConfigError) as ctx:
            Settings.from_env({})
        self.assertEqual(len(ctx.exception.problems), 1)
        self.assertIn("DATABASE_URL: required", ctx.exception.problems[0])

    def test_placeholder_url_from_example_is_rejected(self):
        example = Path(__file__).parents[2].joinpath(".env.example").read_text()
        line = next(l for l in example.splitlines() if l.startswith("DATABASE_URL="))
        with self.assertRaises(ConfigError) as ctx:
            Settings.from_env({"DATABASE_URL": line.split("=", 1)[1]})
        self.assertIn("placeholder", ctx.exception.problems[0])

    def test_password_never_appears_in_errors_or_repr(self):
        with self.assertRaises(ConfigError) as ctx:
            Settings.from_env({"DATABASE_URL": URL.replace("+asyncpg", ""), "DB_POOL_SIZE": "0"})
        self.assertNotIn("Sup3rSecretPw", ctx.exception.user_message)
        s = Settings.from_env({"DATABASE_URL": URL})
        self.assertNotIn("Sup3rSecretPw", repr(s))
        self.assertEqual(s.secrets(), ["Sup3rSecretPw"])

    def test_cross_field_rules(self):
        with self.assertRaises(ConfigError) as ctx:
            Settings.from_env({"DATABASE_URL": URL, "DB_CONNECT_TIMEOUT_S": "30", "DB_TOTAL_TIMEOUT_S": "10"})
        self.assertIn("DB_TOTAL_TIMEOUT_S", ctx.exception.problems[0])
        with self.assertRaises(ConfigError):
            Settings.from_env({"DATABASE_URL": URL, "DB_RETRY_BASE_DELAY_MS": "900", "DB_RETRY_MAX_DELAY_MS": "100"})

    def test_blank_values_use_defaults(self):
        s = Settings.from_env({"DATABASE_URL": URL, "DB_POOL_SIZE": "  ", "LOG_LEVEL": ""})
        self.assertEqual((s.db_pool_size, s.log_level), (1, "INFO"))

    def test_every_variable_read_is_documented_in_env_example(self):
        source = Path(config.__file__).read_text()
        read = set(re.findall(r'\br\.(?:text|choice|integer|number|database_url)\(\s*"([A-Z][A-Z0-9_]+)"', source))
        read.add(config.ENV_FILE_VAR)
        self.assertGreaterEqual(len(read), 15, "pattern no longer finds the settings reads; fix this test")
        example = Path(__file__).parents[2].joinpath(".env.example").read_text()
        missing = sorted(name for name in read if name not in example)
        self.assertEqual(missing, [], f"undocumented in .env.example: {missing}")


class TestEnvFile(unittest.TestCase):
    def test_empty_override_loads_nothing(self):
        self.assertIsNone(load_env_file({"ASSET_MCP_ENV_FILE": ""}))

    def test_missing_explicit_file_is_a_config_error(self):
        with self.assertRaises(ConfigError):
            load_env_file({"ASSET_MCP_ENV_FILE": "/nonexistent/.env"})

    def test_real_environment_wins_over_file(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "x.env")
            f.write_text("ZZ_FROM_FILE=file\nZZ_BOTH=file\n")
            with patch.dict(os.environ, {"ZZ_BOTH": "env"}, clear=False):
                self.assertEqual(load_env_file({"ASSET_MCP_ENV_FILE": str(f)}), str(f))
                self.assertEqual(os.environ["ZZ_FROM_FILE"], "file")
                self.assertEqual(os.environ["ZZ_BOTH"], "env")
            os.environ.pop("ZZ_FROM_FILE", None)


if __name__ == "__main__":
    unittest.main()
