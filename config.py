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


def _parse_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    val = raw.strip().lower()
    if val in ("1", "true", "yes", "on"):
        return True
    if val in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"Environment variable {name} must be a boolean, got {raw!r}")


def is_loopback_host(host: str) -> bool:
    return host.strip().lower() in ("127.0.0.1", "localhost", "::1", "[::1]")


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
    allowed_origins: tuple[str, ...] = ()
    rate_limit_rpm: int = 120
    require_https: bool = False
    mcp_auth_jwt_secret: str = ""
    mcp_auth_jwks_url: str = ""
    mcp_auth_issuer: str = ""
    mcp_auth_audience: str = ""
    db_ssl_ca_file: str | None = None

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

        host = os.getenv("HOST", "127.0.0.1").strip() or "127.0.0.1"
        raw_origins = os.getenv("ALLOWED_ORIGINS", "")
        allowed_origins = tuple(o.strip() for o in raw_origins.split(",") if o.strip())

        db_ssl_mode = os.getenv("DB_SSL_MODE", "require").strip().lower() or "require"
        db_ssl_ca_file = os.getenv("DB_SSL_CA_FILE", "").strip() or None
        if db_ssl_ca_file and not os.path.isfile(db_ssl_ca_file):
            raise ValueError(f"DB_SSL_CA_FILE not found: {db_ssl_ca_file}")

        return cls(
            database_url=os.getenv("DATABASE_URL", "").strip(),
            mcp_server_name=os.getenv("MCP_SERVER_NAME", "asset-accounting-mcp").strip() or "asset-accounting-mcp",
            mcp_auth_token=os.getenv("MCP_AUTH_TOKEN", "").strip(),
            mcp_transport=transport,
            host=host,
            port=_parse_int("PORT", 8000, minimum=1, maximum=65535),
            db_pool_size=_parse_int("DB_POOL_SIZE", 1, minimum=1, maximum=50),
            db_max_overflow=_parse_int("DB_MAX_OVERFLOW", 0, minimum=0, maximum=50),
            db_statement_timeout_ms=_parse_int("DB_STATEMENT_TIMEOUT_MS", 10000, minimum=500, maximum=60000),
            db_ssl_mode=db_ssl_mode,
            db_ssl_ca_file=db_ssl_ca_file,
            max_results=_parse_int("MAX_RESULTS", 100, minimum=1, maximum=500),
            log_level=log_level,
            allowed_origins=allowed_origins,
            rate_limit_rpm=_parse_int("RATE_LIMIT_RPM", 120, minimum=1, maximum=10000),
            require_https=_parse_bool("REQUIRE_HTTPS", not is_loopback_host(host)),
            mcp_auth_jwt_secret=os.getenv("MCP_AUTH_JWT_SECRET", "").strip(),
            mcp_auth_jwks_url=os.getenv("MCP_AUTH_JWKS_URL", "").strip(),
            mcp_auth_issuer=os.getenv("MCP_AUTH_ISSUER", "").strip(),
            mcp_auth_audience=os.getenv("MCP_AUTH_AUDIENCE", "").strip(),
        )
