"""Configuration management for the Asset Accounting MCP server."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal

from dotenv import load_dotenv

TransportMode = Literal["stdio", "http"]


def _parse_int(name: str, default: int, *, minimum: int | None = None, maximum: int | None = None) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        value = default
    else:
        try:
            value = int(raw.strip())
        except ValueError as exc:
            raise ValueError(f"Environment variable {name} must be an integer, got {raw!r}") from exc

    if minimum is not None and value < minimum:
        raise ValueError(f"Environment variable {name} must be >= {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise ValueError(f"Environment variable {name} must be <= {maximum}, got {value}")
    return value


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated runtime settings loaded from environment variables."""

    database_url: str
    mcp_server_name: str
    mcp_auth_token: str
    mcp_transport: TransportMode
    host: str
    port: int
    db_pool_size: int
    db_max_overflow: int
    db_statement_timeout_ms: int
    db_ssl_mode: str
    max_results: int
    log_level: str

    @classmethod
    def from_env(cls, *, load_env_file: bool = True) -> Settings:
        """Load and validate settings from environment variables."""
        if load_env_file:
            load_dotenv()

        raw_transport = os.getenv("MCP_TRANSPORT", "").strip().lower()
        if raw_transport:
            if raw_transport not in ("stdio", "http"):
                raise ValueError(f"MCP_TRANSPORT must be 'stdio' or 'http', got {raw_transport!r}")
            transport: TransportMode = raw_transport  # type: ignore[assignment]
        else:
            # Render and similar PaaS platforms set PORT when expecting an HTTP server.
            transport = "http" if os.getenv("PORT", "").strip() else "stdio"

        log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO"
        if log_level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            raise ValueError(f"Invalid LOG_LEVEL: {log_level!r}")

        return cls(
            database_url=os.getenv("DATABASE_URL", "").strip(),
            mcp_server_name=os.getenv("MCP_SERVER_NAME", "asset-accounting-mcp").strip() or "asset-accounting-mcp",
            mcp_auth_token=os.getenv("MCP_AUTH_TOKEN", "").strip(),
            mcp_transport=transport,
            host=os.getenv("HOST", "0.0.0.0").strip() or "0.0.0.0",
            port=_parse_int("PORT", 8000, minimum=1, maximum=65535),
            db_pool_size=_parse_int("DB_POOL_SIZE", 1, minimum=1, maximum=50),
            db_max_overflow=_parse_int("DB_MAX_OVERFLOW", 0, minimum=0, maximum=50),
            db_statement_timeout_ms=_parse_int("DB_STATEMENT_TIMEOUT_MS", 10000, minimum=500, maximum=60000),
            db_ssl_mode=os.getenv("DB_SSL_MODE", "require").strip().lower() or "require",
            max_results=_parse_int("MAX_RESULTS", 100, minimum=1, maximum=500),
            log_level=log_level,
        )
