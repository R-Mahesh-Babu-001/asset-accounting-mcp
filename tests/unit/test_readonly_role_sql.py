"""Unit tests verifying supabase_readonly_role.sql is idempotent and least-privilege."""

from __future__ import annotations

import pathlib
import unittest

SQL_PATH = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "supabase_readonly_role.sql"


class TestReadOnlyRoleSql(unittest.TestCase):
    def setUp(self) -> None:
        self.sql = SQL_PATH.read_text(encoding="utf-8")

    def test_role_creation_is_idempotent(self) -> None:
        self.assertIn("IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'asset_mcp_reader')", self.sql)
        self.assertIn("DROP POLICY IF EXISTS asset_mcp_reader_select", self.sql)

    def test_sets_read_only_and_statement_timeout(self) -> None:
        self.assertIn("ALTER ROLE asset_mcp_reader SET default_transaction_read_only = on;", self.sql)
        self.assertIn("ALTER ROLE asset_mcp_reader SET statement_timeout = '10000';", self.sql)

    def test_grants_select_only(self) -> None:
        self.assertIn("REVOKE ALL PRIVILEGES ON TABLE public.asset_accounting_records FROM asset_mcp_reader;", self.sql)
        self.assertIn("GRANT SELECT ON TABLE public.asset_accounting_records TO asset_mcp_reader;", self.sql)
        self.assertNotIn("GRANT INSERT", self.sql)
        self.assertNotIn("GRANT UPDATE", self.sql)
        self.assertNotIn("GRANT DELETE", self.sql)


if __name__ == "__main__":
    unittest.main()
