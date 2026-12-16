"""Logging: stderr only, with secrets redacted.

On the stdio transport, stdout carries the JSON-RPC stream; anything else written there corrupts the
protocol. This module installs exactly one handler, on stderr, and redacts the *final formatted text*
(message, arguments and tracebacks alike) so a secret cannot slip through an exception message.
"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Iterable
from urllib.parse import quote

REDACTED = "***"

# scheme://user:password@host  ->  scheme://user:***@host
_URL_USERINFO = re.compile(r"(?P<scheme>[A-Za-z][A-Za-z0-9+.\-]*://)(?P<user>[^:/@\s]*):(?P<pw>[^@\s/]*)@")
# Authorization: Bearer abc.def  ->  Bearer ***
_BEARER = re.compile(r"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=\-]+")
# password=..., MCP_AUTH_TOKEN: "...", api_key = ..., authorization=...  ->  key=***
# Deliberately broad: any key containing these words is masked, so e.g. max_tokens=100 is masked too.
# Over-masking a log line is the safe failure; under-masking is not.
_KEY_VALUE = re.compile(
    r"""(?ix)
    \b(?P<key>[A-Za-z0-9_.\-]*(?:password|passwd|pwd|secret|token|api[_\-]?key|authorization)[A-Za-z0-9_.\-]*)
    (?P<sep>\s*[=:]\s*)
    (?P<val>(?:(?:Bearer|Basic)\s+)?(?:"[^"]*"|'[^']*'|[^\s,;&]+))
    """
)

_registered: set[str] = set()


def register_secrets(values: Iterable[str]) -> None:
    """Remember literal secrets so they are masked wherever they appear, in any format."""
    for v in values:
        if v and len(v) >= 4:
            _registered.add(v)
            _registered.add(quote(v, safe=""))


def redact(text: str) -> str:
    """Return ``text`` with credentials masked. Idempotent."""
    text = _URL_USERINFO.sub(lambda m: f"{m['scheme']}{m['user']}:{REDACTED}@", text)
    text = _BEARER.sub(lambda m: f"{m[1]} {REDACTED}", text)
    text = _KEY_VALUE.sub(lambda m: f"{m['key']}{m['sep']}{REDACTED}", text)
    # Longest first so a secret that contains another secret is masked whole.
    for secret in sorted(_registered, key=len, reverse=True):
        text = text.replace(secret, REDACTED)
    return text


class RedactingFormatter(logging.Formatter):
    """Formats a record normally, then redacts the whole result (including exception text)."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def configure_logging(level: str = "INFO", secrets: Iterable[str] = ()) -> None:
    """Install the single stderr handler on the root logger. Safe to call more than once.

    Call this *before* constructing ``MCPServer``: the SDK calls ``logging.basicConfig``, which does
    nothing when the root logger already has a handler, so this configuration wins.
    """
    register_secrets(secrets)
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        RedactingFormatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    )
    root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    logging.captureWarnings(True)
