"""Entry point: ``python -m asset_accounting_mcp`` (or the ``asset-accounting-mcp`` script).

Foundation scope: stdio transport only. HTTP is added later behind authentication (PLAN.md, S5); until then
there is deliberately no way to start an unauthenticated network listener from this package.
"""

from __future__ import annotations

import argparse
import logging
import sys

from . import __version__
from .config import Settings, load_env_file
from .utils.errors import ConfigError
from .utils.logging_config import configure_logging

logger = logging.getLogger("asset_accounting_mcp")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="asset-accounting-mcp", description="Read-only asset accounting MCP server (stdio).")
    parser.add_argument("--check-config", action="store_true", help="validate configuration and exit")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)

    configure_logging("INFO")  # so configuration problems are reported through the same redacted stderr logger
    try:
        env_file = load_env_file()
        settings = Settings.from_env()
    except ConfigError as exc:
        logger.error("%s", exc.user_message)
        return 2

    configure_logging(settings.log_level, secrets=settings.secrets())
    logger.info("configuration ok (env file: %s)", env_file or "none; using process environment")
    if args.check_config:
        return 0

    from .server import build_server  # imported late so a config error never pays the SDK import cost

    server = build_server(settings)
    logger.info("starting %s %s on stdio", settings.mcp_server_name, __version__)
    try:
        server.run(transport="stdio")
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
