"""Pure ASGI security middleware for HTTP MCP deployments.

Provides:
- ``BearerAuthMiddleware``: static high-entropy Bearer token (>= 32 chars) and/or
  JWT Bearer validation (signature, ``exp``, ``iss``, ``aud``).
- ``OriginValidationMiddleware``: DNS-rebinding / cross-origin protection per the MCP spec.
- ``EnforceHTTPSMiddleware``: rejects plain-HTTP requests when TLS is required.
- ``RateLimitMiddleware``: per-client-IP rate limiting with bounded memory.
"""

from __future__ import annotations

import json
import secrets
import time
from collections import OrderedDict, deque
from collections.abc import Iterable
from urllib.parse import urlparse

import jwt
from jwt import PyJWKClient
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MIN_TOKEN_LENGTH = 32
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_JWT_ALGORITHMS = ("HS256", "HS384", "HS512", "RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "EdDSA")


def _get_header(scope: Scope, target_name: bytes) -> str:
    for name, value in scope.get("headers", []):
        if name.lower() == target_name:
            return value.decode("latin-1")
    return ""


async def _send_json_error(
    send: Send,
    status: int,
    error: str,
    *,
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    body = json.dumps({"error": error}).encode("utf-8")
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
        (b"x-content-type-options", b"nosniff"),
        (b"cache-control", b"no-store"),
    ]
    if extra_headers:
        headers.extend(extra_headers)
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class BearerAuthMiddleware:
    """Require ``Authorization: Bearer <token>`` on HTTP routes except exempt health paths.

    Supports either a static high-entropy token (>= 32 chars) or JWT verification
    with mandatory ``iss``, ``aud``, and ``exp`` claims (or both).

    Implemented as pure ASGI middleware (rather than BaseHTTPMiddleware) so
    streaming HTTP / SSE responses are never buffered or interrupted.
    """

    def __init__(
        self,
        app: ASGIApp,
        token: str = "",
        *,
        exempt_paths: Iterable[str] = ("/health", "/ready"),
        min_token_length: int = MIN_TOKEN_LENGTH,
        jwt_secret: str = "",
        jwks_url: str = "",
        issuer: str = "",
        audience: str = "",
    ) -> None:
        has_static = bool(token)
        has_jwt = bool(jwt_secret or jwks_url)
        if not has_static and not has_jwt:
            raise ValueError(
                "BearerAuthMiddleware requires a non-empty static token or JWT configuration"
            )
        if has_static and len(token) < min_token_length:
            raise ValueError(
                f"Static MCP_AUTH_TOKEN must be at least {min_token_length} characters long"
            )
        if has_jwt and (not issuer or not audience):
            raise ValueError(
                "JWT authentication requires both issuer (iss) and audience (aud) to be configured"
            )

        self.app = app
        self.token = token
        self.exempt_paths = frozenset(exempt_paths)
        self.jwt_secret = jwt_secret
        self.issuer = issuer
        self.audience = audience
        self._jwk_client = PyJWKClient(jwks_url) if jwks_url else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path in self.exempt_paths:
            await self.app(scope, receive, send)
            return

        auth_header = _get_header(scope, b"authorization")
        if not self._is_authorized(auth_header):
            await _send_json_error(
                send,
                401,
                "Unauthorized",
                extra_headers=[(b"www-authenticate", b"Bearer")],
            )
            return

        async def send_with_security_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                names = {k.lower() for k, _ in headers}
                if b"x-content-type-options" not in names:
                    headers.append((b"x-content-type-options", b"nosniff"))
                if b"cache-control" not in names:
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_security_headers)

    def _is_authorized(self, auth_header: str) -> bool:
        parts = auth_header.strip().split(None, 1)
        if len(parts) != 2:
            return False
        scheme, credentials = parts
        if scheme.lower() != "bearer":
            return False
        credentials = credentials.strip()
        if not credentials:
            return False

        if self.token and secrets.compare_digest(
            credentials.encode("utf-8", errors="surrogateescape"),
            self.token.encode("utf-8", errors="surrogateescape"),
        ):
            return True

        if self.jwt_secret or self._jwk_client is not None:
            return self._verify_jwt(credentials)

        return False

    def _verify_jwt(self, token: str) -> bool:
        try:
            if self._jwk_client is not None:
                signing_key = self._jwk_client.get_signing_key_from_jwt(token).key
                algorithms = ["RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "EdDSA"]
            else:
                signing_key = self.jwt_secret
                algorithms = ["HS256", "HS384", "HS512"]

            jwt.decode(
                token,
                signing_key,
                algorithms=algorithms,
                issuer=self.issuer,
                audience=self.audience,
                options={
                    "require": ["exp", "iss", "aud"],
                    "verify_signature": True,
                    "verify_exp": True,
                    "verify_iss": True,
                    "verify_aud": True,
                },
            )
            return True
        except jwt.PyJWTError:
            return False


class OriginValidationMiddleware:
    """Validate the HTTP ``Origin`` header to prevent DNS-rebinding / CSRF attacks."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        allowed_origins: Iterable[str] = (),
        allow_loopback_origins: bool = False,
    ) -> None:
        self.app = app
        self.allowed_origins = frozenset(o.rstrip("/").lower() for o in allowed_origins if o.strip())
        self.allow_loopback_origins = allow_loopback_origins

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        origin = _get_header(scope, b"origin").strip()
        if origin and not self._is_allowed_origin(origin):
            await _send_json_error(send, 403, "Forbidden origin")
            return

        await self.app(scope, receive, send)

    def _is_allowed_origin(self, origin: str) -> bool:
        normalized = origin.rstrip("/").lower()
        if self.allowed_origins:
            return normalized in self.allowed_origins
        if not self.allow_loopback_origins:
            return False
        parsed = urlparse(normalized)
        if parsed.scheme not in ("http", "https"):
            return False
        return (parsed.hostname or "").lower() in _LOOPBACK_HOSTS


class EnforceHTTPSMiddleware:
    """Reject non-HTTPS requests when ``REQUIRE_HTTPS`` is enabled (e.g. non-loopback deploys)."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        exempt_paths: Iterable[str] = ("/health",),
    ) -> None:
        self.app = app
        self.exempt_paths = frozenset(exempt_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        if scope.get("path", "") in self.exempt_paths:
            await self.app(scope, receive, send)
            return

        forwarded_proto = _get_header(scope, b"x-forwarded-proto").split(",")[0].strip().lower()
        effective_scheme = forwarded_proto or str(scope.get("scheme", "http")).lower()
        if effective_scheme != "https":
            await _send_json_error(send, 403, "HTTPS is required")
            return

        await self.app(scope, receive, send)


class RateLimitMiddleware:
    """Per-client-IP sliding-window rate limiter with bounded state."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        requests_per_minute: int = 120,
        window_seconds: float = 60.0,
        max_clients: int = 10_000,
    ) -> None:
        if requests_per_minute < 1:
            raise ValueError("requests_per_minute must be >= 1")
        self.app = app
        self.limit = requests_per_minute
        self.window_seconds = window_seconds
        self.max_clients = max_clients
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        client_ip = self._client_ip(scope)
        now = time.monotonic()
        cutoff = now - self.window_seconds

        bucket = self._buckets.get(client_ip)
        if bucket is None:
            if len(self._buckets) >= self.max_clients:
                self._buckets.popitem(last=False)
            bucket = deque()
            self._buckets[client_ip] = bucket
        else:
            self._buckets.move_to_end(client_ip)

        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

        if len(bucket) >= self.limit:
            retry_after = max(1, int(bucket[0] + self.window_seconds - now) + 1)
            await _send_json_error(
                send,
                429,
                "Too Many Requests",
                extra_headers=[(b"retry-after", str(retry_after).encode("ascii"))],
            )
            return

        bucket.append(now)
        await self.app(scope, receive, send)

    @staticmethod
    def _client_ip(scope: Scope) -> str:
        forwarded = _get_header(scope, b"x-forwarded-for")
        if forwarded:
            first = forwarded.split(",")[0].strip()
            if first:
                return first
        client = scope.get("client")
        if client and isinstance(client, (tuple, list)) and client[0]:
            return str(client[0])
        return "unknown"
