"""Pure ASGI Bearer-token authentication middleware for HTTP MCP deployments."""

from __future__ import annotations

import json
import secrets
from typing import Iterable

from starlette.types import ASGIApp, Receive, Scope, Send


class BearerAuthMiddleware:
    """Require `Authorization: Bearer <token>` on HTTP routes except exempt health paths.

    Implemented as pure ASGI middleware (rather than BaseHTTPMiddleware) so
    streaming HTTP / SSE responses are never buffered or interrupted.
    """

    def __init__(
        self,
        app: ASGIApp,
        token: str,
        *,
        exempt_paths: Iterable[str] = ("/health", "/ready"),
    ) -> None:
        if not token:
            raise ValueError("BearerAuthMiddleware requires a non-empty token")
        self.app = app
        self.token = token
        self.exempt_paths = frozenset(exempt_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path in self.exempt_paths:
            await self.app(scope, receive, send)
            return

        auth_header = self._get_header(scope, b"authorization")
        if not self._is_authorized(auth_header):
            await self._send_unauthorized(send)
            return

        await self.app(scope, receive, send)

    @staticmethod
    def _get_header(scope: Scope, target_name: bytes) -> str:
        for name, value in scope.get("headers", []):
            if name.lower() == target_name:
                return value.decode("latin-1")
        return ""

    def _is_authorized(self, auth_header: str) -> bool:
        parts = auth_header.strip().split(None, 1)
        if len(parts) != 2:
            return False
        scheme, credentials = parts
        if scheme.lower() != "bearer":
            return False
        return secrets.compare_digest(credentials.strip(), self.token)

    @staticmethod
    async def _send_unauthorized(send: Send) -> None:
        body = json.dumps({"error": "Unauthorized"}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"www-authenticate", b"Bearer"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
