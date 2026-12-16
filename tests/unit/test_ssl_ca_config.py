"""Unit tests for DB_SSL_MODE=verify-full with DB_SSL_CA_FILE (M-5)."""

from __future__ import annotations

import os
import ssl
import tempfile
import unittest
from unittest.mock import patch

import certifi

import config as legacy_config
import database as legacy_database
from asset_accounting_mcp.config import Settings as V2Settings
from asset_accounting_mcp.services.engine import create_engine
from asset_accounting_mcp.utils.errors import ConfigError

BASE_URL = "postgresql+asyncpg://reader:hunter2pw@db.example.test:5432/postgres"


class TestSslCaConfig(unittest.TestCase):
    def test_v2_verify_full_with_ca_file_builds_verified_ssl_context(self) -> None:
        ca_path = certifi.where()
        settings = V2Settings.from_env(
            {
                "DATABASE_URL": BASE_URL,
                "DB_SSL_MODE": "verify-full",
                "DB_SSL_CA_FILE": ca_path,
            }
        )
        self.assertEqual(settings.db_ssl_mode, "verify-full")
        self.assertEqual(settings.db_ssl_ca_file, ca_path)
        engine = create_engine(settings)
        self.assertIsNotNone(engine)

    def test_v2_missing_ca_file_raises_config_error(self) -> None:
        with self.assertRaises(ConfigError):
            V2Settings.from_env(
                {
                    "DATABASE_URL": BASE_URL,
                    "DB_SSL_MODE": "verify-full",
                    "DB_SSL_CA_FILE": "/nonexistent/ca-bundle.crt",
                }
            )

    def test_legacy_verify_full_builds_ssl_context_and_missing_file_raises(self) -> None:
        ca_path = certifi.where()
        with patch.dict(
            os.environ,
            {
                "DATABASE_URL": BASE_URL,
                "DB_SSL_MODE": "verify-full",
                "DB_SSL_CA_FILE": ca_path,
            },
            clear=True,
        ):
            s = legacy_config.Settings.from_env(load_env_file=False)
            args = legacy_database._build_connect_args(s)
            self.assertIsInstance(args["ssl"], ssl.SSLContext)
            self.assertTrue(args["ssl"].check_hostname)
            self.assertEqual(args["ssl"].verify_mode, ssl.CERT_REQUIRED)

        with tempfile.TemporaryDirectory() as tmp:
            missing = os.path.join(tmp, "missing.crt")
            with (
                patch.dict(
                    os.environ,
                    {"DATABASE_URL": BASE_URL, "DB_SSL_CA_FILE": missing},
                    clear=True,
                ),
                self.assertRaises(ValueError),
            ):
                legacy_config.Settings.from_env(load_env_file=False)


if __name__ == "__main__":
    unittest.main()
