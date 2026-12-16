import io
import logging
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout

from asset_accounting_mcp.utils import logging_config as lc


class TestRedact(unittest.TestCase):
    def test_url_password(self):
        out = lc.redact("connecting to postgresql+asyncpg://reader:p%40ss@db.example.test:5432/x")
        self.assertEqual(out, "connecting to postgresql+asyncpg://reader:***@db.example.test:5432/x")

    def test_bearer_and_key_value_forms(self):
        self.assertEqual(lc.redact("Authorization: Bearer abc.DEF-123"), "Authorization: ***")  # key=value form wins
        self.assertEqual(lc.redact("sent Bearer abc.DEF-123 to server"), "sent Bearer *** to server")
        self.assertEqual(lc.redact("MCP_AUTH_TOKEN=abc123"), "MCP_AUTH_TOKEN=***")
        self.assertEqual(lc.redact('password: "two words"'), "password: ***")
        self.assertEqual(lc.redact("api_key = k-1"), "api_key = ***")

    def test_does_not_mangle_harmless_text(self):
        for text in ("retry 1 of 2 in 0.25s", "tokenizer ready", "cost center CC-100", "sqlstate=57014 after 12 ms"):
            self.assertEqual(lc.redact(text), text)

    def test_over_masking_is_deliberate(self):
        self.assertEqual(lc.redact("max_tokens=100"), "max_tokens=***")

    def test_idempotent(self):
        once = lc.redact("password=abc postgresql://u:pw@h/d")
        self.assertEqual(lc.redact(once), once)

    def test_registered_literal_secret_masked_in_any_format(self):
        lc.register_secrets(["Zz9!secretvalue"])
        self.assertNotIn("Zz9!secretvalue", lc.redact("oops Zz9!secretvalue leaked"))
        self.assertNotIn("Zz9%21secretvalue", lc.redact("encoded Zz9%21secretvalue leaked"))

    def test_registered_secret_inside_longer_secret(self):
        lc.register_secrets(["abcd1234", "abcd1234-extended"])
        self.assertNotIn("extended", lc.redact("v=abcd1234-extended"))


class TestHandlerConfiguration(unittest.TestCase):
    def setUp(self):
        self.root = logging.getLogger()
        self.saved = (list(self.root.handlers), self.root.level)

    def tearDown(self):
        for h in list(self.root.handlers):
            self.root.removeHandler(h)
        for h in self.saved[0]:
            self.root.addHandler(h)
        self.root.setLevel(self.saved[1])

    def test_only_stderr_and_secrets_never_reach_either_stream(self):
        err, out = io.StringIO(), io.StringIO()
        with redirect_stderr(err), redirect_stdout(out):
            lc.configure_logging("DEBUG", secrets=["T0pSecretPw"])
            log = logging.getLogger("t")
            log.info("plain message")
            log.warning("url is %s", "postgresql+asyncpg://u:T0pSecretPw@h/db")  # secret passed as an argument
            try:
                raise RuntimeError("driver said password=T0pSecretPw")
            except RuntimeError:
                log.exception("failed")  # secret inside a traceback
        self.assertEqual(out.getvalue(), "", "nothing may be written to stdout")
        text = err.getvalue()
        self.assertIn("plain message", text)
        self.assertNotIn("T0pSecretPw", text)
        self.assertIn("Traceback", text)

    def test_exactly_one_handler_and_it_targets_stderr(self):
        lc.configure_logging("INFO")
        lc.configure_logging("INFO")  # idempotent
        handlers = self.root.handlers
        self.assertEqual(len(handlers), 1)
        self.assertIs(handlers[0].stream, sys.stderr)
        self.assertIsInstance(handlers[0].formatter, lc.RedactingFormatter)


if __name__ == "__main__":
    unittest.main()
