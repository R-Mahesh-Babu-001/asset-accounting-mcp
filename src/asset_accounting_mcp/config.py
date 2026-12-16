"""Configuration: read from environment variables, validated once at startup.

All problems are collected and reported together in a single ``ConfigError`` so a misconfigured deploy
is fixed in one pass. Secret values (the DATABASE_URL password) are never echoed in a message.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import unquote

from dotenv import find_dotenv, load_dotenv
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from .utils.errors import ConfigError

REQUIRED_SCHEME = "postgresql+asyncpg"
SSL_MODES = ("disable", "allow", "prefer", "require", "verify-ca", "verify-full")
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
ENV_FILE_VAR = "ASSET_MCP_ENV_FILE"


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated runtime settings. ``database_url`` is excluded from ``repr`` on purpose."""

    database_url: str = field(repr=False)
    mcp_server_name: str
    log_level: str
    max_results: int
    # database: connection and pool
    db_ssl_mode: str
    db_ssl_ca_file: str | None = None
    db_pool_size: int = 1
    db_max_overflow: int = 0
    db_max_concurrency: int = 1
    # database: time limits (seconds unless the name says ms)
    db_connect_timeout_s: float = 8.0
    db_pool_timeout_s: float = 10.0
    db_statement_timeout_ms: int = 10_000
    db_total_timeout_s: float = 25.0
    # database: retries (idempotent reads only)
    db_max_retries: int = 2
    db_retry_base_delay_ms: int = 200
    db_retry_max_delay_ms: int = 2_000

    @property
    def db_password(self) -> str | None:
        """The database password, decoded, for log redaction. Never log or display it."""
        try:
            pw = make_url(self.database_url).password
        except ArgumentError:
            return None
        return unquote(pw) if pw else None

    def secrets(self) -> list[str]:
        """Literal secret strings that must never appear in logs."""
        pw = self.db_password
        return [pw] if pw else []

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        """Build settings from ``environ`` (default: ``os.environ``). Raises ConfigError listing every problem."""
        env = os.environ if environ is None else environ
        r = _Reader(env)

        database_url = r.database_url("DATABASE_URL")
        name = r.text("MCP_SERVER_NAME", "asset-accounting-mcp")
        log_level = r.choice("LOG_LEVEL", "INFO", LOG_LEVELS, upper=True)
        max_results = r.integer("MAX_RESULTS", 100, 1, 500)

        ssl_mode = r.choice("DB_SSL_MODE", "require", SSL_MODES)
        ssl_ca_file = r.existing_file("DB_SSL_CA_FILE")
        pool_size = r.integer("DB_POOL_SIZE", 1, 1, 50)
        max_overflow = r.integer("DB_MAX_OVERFLOW", 0, 0, 50)
        max_concurrency = r.integer("DB_MAX_CONCURRENCY", pool_size + max_overflow, 1, 100)

        connect_timeout = r.number("DB_CONNECT_TIMEOUT_S", 8.0, 1.0, 60.0)
        pool_timeout = r.number("DB_POOL_TIMEOUT_S", 10.0, 0.5, 60.0)
        statement_timeout = r.integer("DB_STATEMENT_TIMEOUT_MS", 10_000, 500, 60_000)
        total_timeout = r.number("DB_TOTAL_TIMEOUT_S", 25.0, 2.0, 120.0)

        max_retries = r.integer("DB_MAX_RETRIES", 2, 0, 5)
        retry_base = r.integer("DB_RETRY_BASE_DELAY_MS", 200, 10, 5_000)
        retry_max = r.integer("DB_RETRY_MAX_DELAY_MS", 2_000, 10, 30_000)

        # Cross-field rules (only meaningful when the individual values parsed).
        if not r.problems:
            if retry_max < retry_base:
                r.problems.append(
                    f"DB_RETRY_MAX_DELAY_MS ({retry_max}) must be >= DB_RETRY_BASE_DELAY_MS ({retry_base})"
                )
            if total_timeout < connect_timeout:
                r.problems.append(
                    f"DB_TOTAL_TIMEOUT_S ({total_timeout:g}) must be >= DB_CONNECT_TIMEOUT_S ({connect_timeout:g})"
                )
            if statement_timeout / 1000 > total_timeout:
                r.problems.append(
                    f"DB_STATEMENT_TIMEOUT_MS ({statement_timeout}) must not exceed "
                    f"DB_TOTAL_TIMEOUT_S ({total_timeout:g}) expressed in ms"
                )

        if r.problems:
            raise ConfigError(r.problems)

        return cls(
            database_url=database_url,
            mcp_server_name=name,
            log_level=log_level,
            max_results=max_results,
            db_ssl_mode=ssl_mode,
            db_ssl_ca_file=ssl_ca_file,
            db_pool_size=pool_size,
            db_max_overflow=max_overflow,
            db_max_concurrency=max_concurrency,
            db_connect_timeout_s=connect_timeout,
            db_pool_timeout_s=pool_timeout,
            db_statement_timeout_ms=statement_timeout,
            db_total_timeout_s=total_timeout,
            db_max_retries=max_retries,
            db_retry_base_delay_ms=retry_base,
            db_retry_max_delay_ms=retry_max,
        )


def load_env_file(environ: Mapping[str, str] | None = None) -> str | None:
    """Load a ``.env`` file into ``os.environ`` without overriding variables that are already set.

    Resolution: ``ASSET_MCP_ENV_FILE`` if set (empty string = load nothing, used by tests), otherwise the
    nearest ``.env`` above this package, otherwise one in the working directory. Returns the path loaded.
    """
    env = os.environ if environ is None else environ
    explicit = env.get(ENV_FILE_VAR)
    if explicit is not None:
        if explicit == "":
            return None
        if not os.path.isfile(explicit):
            raise ConfigError([f"{ENV_FILE_VAR}: file not found: {explicit}"])
        load_dotenv(explicit, override=False)
        return explicit
    path = find_dotenv(usecwd=False) or find_dotenv(usecwd=True)
    if path:
        load_dotenv(path, override=False)
        return path
    return None


class _Reader:
    """Typed readers over an env mapping that accumulate problems instead of raising on the first one."""

    def __init__(self, env: Mapping[str, str]) -> None:
        self._env = env
        self.problems: list[str] = []

    def _raw(self, name: str) -> str | None:
        value = self._env.get(name)
        if value is None or not value.strip():
            return None
        return value.strip()

    def text(self, name: str, default: str) -> str:
        return self._raw(name) or default

    def choice(self, name: str, default: str, allowed: tuple[str, ...], *, upper: bool = False) -> str:
        raw = self._raw(name)
        if raw is None:
            return default
        value = raw.upper() if upper else raw.lower()
        if value not in allowed:
            self.problems.append(f"{name}: must be one of {', '.join(allowed)}; got {raw!r}")
            return default
        return value

    def integer(self, name: str, default: int, minimum: int, maximum: int) -> int:
        raw = self._raw(name)
        if raw is None:
            return default
        try:
            value = int(raw)
        except ValueError:
            self.problems.append(f"{name}: must be an integer between {minimum} and {maximum}; got {raw!r}")
            return default
        if not minimum <= value <= maximum:
            self.problems.append(f"{name}: must be between {minimum} and {maximum}; got {value}")
            return default
        return value

    def number(self, name: str, default: float, minimum: float, maximum: float) -> float:
        raw = self._raw(name)
        if raw is None:
            return default
        try:
            value = float(raw)
        except ValueError:
            self.problems.append(f"{name}: must be a number between {minimum:g} and {maximum:g}; got {raw!r}")
            return default
        if not minimum <= value <= maximum:
            self.problems.append(f"{name}: must be between {minimum:g} and {maximum:g}; got {value:g}")
            return default
        return value

    def existing_file(self, name: str) -> str | None:
        raw = self._raw(name)
        if raw is None:
            return None
        if not os.path.isfile(raw):
            self.problems.append(f"{name}: file not found: {raw}")
            return None
        return raw

    def database_url(self, name: str) -> str:
        """Validate the shape of the URL without ever echoing it (it contains a password)."""
        raw = self._raw(name)
        if raw is None:
            self.problems.append(f"{name}: required (a postgresql+asyncpg database URL; see .env.example)")
            return ""
        if "<" in raw or "REPLACE" in raw.upper() or "YOUR_PROJECT_REF" in raw.upper():
            self.problems.append(f"{name}: still contains placeholder text from .env.example")
            return ""
        try:
            url = make_url(raw)
        except ArgumentError:
            self.problems.append(
                f"{name}: not a valid database URL (see .env.example for the expected form; "
                "percent-encode special characters in the password)"
            )
            return ""
        if url.drivername != REQUIRED_SCHEME:
            self.problems.append(f"{name}: scheme must be '{REQUIRED_SCHEME}', got '{url.drivername}'")
        if not url.host:
            self.problems.append(f"{name}: host is missing")
        if not url.username:
            self.problems.append(f"{name}: user name is missing")
        if not url.database:
            self.problems.append(f"{name}: database name is missing (the part after the last '/')")
        return raw
