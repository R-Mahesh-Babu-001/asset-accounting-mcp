"""Error taxonomy.

Every failure that can reach an MCP client is an ``AppError`` carrying a ``user_message``: actionable,
free of hostnames, credentials, SQL and driver text. Raw causes are chained (``__cause__``) and logged
(redacted) on the server side only.
"""

from __future__ import annotations


class AppError(Exception):
    """Base class. ``user_message`` is safe to show to a model; ``retryable`` drives the retry policy."""

    code: str = "internal_error"
    retryable: bool = False

    def __init__(self, user_message: str, *, retry_after_s: float | None = None) -> None:
        super().__init__(user_message)
        self.user_message = user_message
        # Optional server-supplied hint; the retry loop never waits less than this.
        self.retry_after_s = retry_after_s


class ConfigError(AppError):
    """Invalid configuration. Raised at startup, never inside a tool call."""

    code = "invalid_configuration"

    def __init__(self, problems: list[str]) -> None:
        self.problems = list(problems)
        noun = "problem" if len(self.problems) == 1 else "problems"
        lines = [f"Invalid configuration ({len(self.problems)} {noun}):"]
        lines += [f"  - {p}" for p in self.problems]
        lines.append("Set these as environment variables or in a .env file (see .env.example).")
        super().__init__("\n".join(lines))


class DatabaseUnavailable(AppError):
    """Cannot connect, or the connection dropped. Transient, so retryable."""

    code = "database_unavailable"
    retryable = True

    def __init__(self, seconds: float | None = None, *, retry_after_s: float | None = None) -> None:
        waited = f" within {seconds:g} s" if seconds is not None else ""
        super().__init__(
            f"The database did not respond{waited} or dropped the connection. "
            "Retry in a few seconds; if it keeps failing, the database may be paused or down.",
            retry_after_s=retry_after_s,
        )


class DatabaseBusy(AppError):
    """Server-side or client-side concurrency limit reached. Transient, so retryable."""

    code = "database_busy"
    retryable = True

    def __init__(self, *, retry_after_s: float | None = None) -> None:
        super().__init__(
            "The server is handling too many requests at once. Retry in a few seconds.",
            retry_after_s=retry_after_s,
        )


class DatabaseTimeout(AppError):
    """The statement exceeded the statement timeout. Not retried: the same query would time out again."""

    code = "database_timeout"

    def __init__(self, seconds: float) -> None:
        super().__init__(
            f"The query took longer than {seconds:g} s and was cancelled. "
            "Narrow the request (add a status or cost_center filter, or lower limit) and try again."
        )


class DatabaseAuthError(AppError):
    """The database rejected the credentials. A configuration problem; retrying cannot help."""

    code = "database_auth_failed"

    def __init__(self) -> None:
        super().__init__(
            "The database rejected this server's credentials. This is a server configuration "
            "problem (DATABASE_URL); retrying will not help."
        )


class DatabaseQueryError(AppError):
    """Any other database-side failure. Details are in the server log, not here."""

    code = "database_query_failed"

    def __init__(self) -> None:
        super().__init__("The database could not run this query. Details are in the server log.")


class InvalidRequest(AppError):
    """The arguments are individually valid but wrong together. Not retryable: the caller must change the request."""

    code = "invalid_request"
