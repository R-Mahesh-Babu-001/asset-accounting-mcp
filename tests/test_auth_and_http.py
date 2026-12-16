"""Unit and security regression tests for pure ASGI HTTP middleware and fail-closed HTTP app."""

from __future__ import annotations

import time
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, patch

import jwt
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

import server
from auth import (
    BearerAuthMiddleware,
    EnforceHTTPSMiddleware,
    OriginValidationMiddleware,
    RateLimitMiddleware,
)
from database import DatabaseError

STRONG_TOKEN = "super-secret-token-at-least-32-chars!"
JWT_SECRET = "test-jwt-hmac-secret-at-least-32-bytes!"
JWT_ISSUER = "https://auth.example.test"
JWT_AUDIENCE = "https://mcp.example.test/mcp"


def _make_app() -> Starlette:
    async def protected(_request):
        return JSONResponse({"ok": True})

    async def health(_request):
        return JSONResponse({"status": "ok"})

    async def ready(_request):
        return JSONResponse({"status": "ready"})

    return Starlette(
        routes=[
            Route("/mcp", protected),
            Route("/health", health),
            Route("/ready", ready),
        ]
    )


class TestBearerAuthMiddleware(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(BearerAuthMiddleware(_make_app(), token=STRONG_TOKEN))

    def test_health_and_ready_bypass_auth(self) -> None:
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.get("/ready").status_code, 200)

    def test_missing_token_returns_401(self) -> None:
        resp = self.client.get("/mcp")
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.headers.get("www-authenticate"), "Bearer")
        self.assertEqual(resp.headers.get("x-content-type-options"), "nosniff")

    def test_wrong_token_returns_401(self) -> None:
        resp = self.client.get("/mcp", headers={"Authorization": "Bearer wrong"})
        self.assertEqual(resp.status_code, 401)

    def test_non_ascii_authorization_header_returns_401_not_500(self) -> None:
        import asyncio

        app = BearerAuthMiddleware(_make_app(), token=STRONG_TOKEN)
        messages: list[dict] = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(msg):
            messages.append(msg)

        scope = {
            "type": "http",
            "method": "GET",
            "path": "/mcp",
            "headers": [(b"authorization", b"Bearer \xe9")],
        }
        asyncio.run(app(scope, receive, send))
        self.assertEqual(messages[0]["status"], 401)

    def test_valid_token_case_insensitive_scheme_succeeds(self) -> None:
        resp = self.client.get("/mcp", headers={"Authorization": f"bearer {STRONG_TOKEN}"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"ok": True})
        self.assertEqual(resp.headers.get("cache-control"), "no-store")

    def test_short_static_token_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            BearerAuthMiddleware(_make_app(), token="too-short")

    def test_jwt_requires_issuer_and_audience_config(self) -> None:
        with self.assertRaises(ValueError):
            BearerAuthMiddleware(_make_app(), jwt_secret=JWT_SECRET, issuer="", audience=JWT_AUDIENCE)
        with self.assertRaises(ValueError):
            BearerAuthMiddleware(_make_app(), jwt_secret=JWT_SECRET, issuer=JWT_ISSUER, audience="")

    def test_jwt_validation_enforces_iss_aud_exp(self) -> None:
        client = TestClient(
            BearerAuthMiddleware(
                _make_app(),
                jwt_secret=JWT_SECRET,
                issuer=JWT_ISSUER,
                audience=JWT_AUDIENCE,
            )
        )
        now = int(time.time())
        valid_tok = jwt.encode(
            {"sub": "u1", "iss": JWT_ISSUER, "aud": JWT_AUDIENCE, "exp": now + 300},
            JWT_SECRET,
            algorithm="HS256",
        )
        self.assertEqual(
            client.get("/mcp", headers={"Authorization": f"Bearer {valid_tok}"}).status_code,
            200,
        )

        bad_cases = [
            {"sub": "u1", "iss": "https://other-issuer.test", "aud": JWT_AUDIENCE, "exp": now + 300},
            {"sub": "u1", "iss": JWT_ISSUER, "aud": "https://other-server.test", "exp": now + 300},
            {"sub": "u1", "iss": JWT_ISSUER, "aud": JWT_AUDIENCE, "exp": now - 10},
            {"sub": "u1", "iss": JWT_ISSUER, "aud": JWT_AUDIENCE},  # missing exp
        ]
        for payload in bad_cases:
            tok = jwt.encode(payload, JWT_SECRET, algorithm="HS256")
            self.assertEqual(
                client.get("/mcp", headers={"Authorization": f"Bearer {tok}"}).status_code,
                401,
            )


class TestOriginValidationMiddleware(unittest.TestCase):
    def test_explicit_allowed_origins(self) -> None:
        client = TestClient(
            OriginValidationMiddleware(_make_app(), allowed_origins=("https://app.example.test",))
        )
        self.assertEqual(client.get("/mcp").status_code, 200)
        self.assertEqual(
            client.get("/mcp", headers={"Origin": "https://app.example.test/"}).status_code,
            200,
        )
        resp = client.get("/mcp", headers={"Origin": "https://evil.example.test"})
        self.assertEqual(resp.status_code, 403)

    def test_loopback_origin_validation_blocks_dns_rebinding(self) -> None:
        client = TestClient(OriginValidationMiddleware(_make_app(), allow_loopback_origins=True))
        self.assertEqual(client.get("/mcp", headers={"Origin": "http://127.0.0.1:3000"}).status_code, 200)
        self.assertEqual(client.get("/mcp", headers={"Origin": "http://localhost:5173"}).status_code, 200)
        self.assertEqual(client.get("/mcp", headers={"Origin": "https://attacker.test"}).status_code, 403)


class TestEnforceHTTPSMiddleware(unittest.TestCase):
    def test_rejects_plain_http_except_health(self) -> None:
        client = TestClient(EnforceHTTPSMiddleware(_make_app()))
        self.assertEqual(client.get("/health").status_code, 200)
        self.assertEqual(client.get("/mcp").status_code, 403)
        self.assertEqual(
            client.get("/mcp", headers={"X-Forwarded-Proto": "http"}).status_code,
            403,
        )
        self.assertEqual(
            client.get("/mcp", headers={"X-Forwarded-Proto": "https"}).status_code,
            200,
        )


class TestRateLimitMiddleware(unittest.TestCase):
    def test_rate_limits_per_client_ip(self) -> None:
        client = TestClient(RateLimitMiddleware(_make_app(), requests_per_minute=2))
        self.assertEqual(client.get("/mcp", headers={"X-Forwarded-For": "1.2.3.4"}).status_code, 200)
        self.assertEqual(client.get("/mcp", headers={"X-Forwarded-For": "1.2.3.4"}).status_code, 200)
        blocked = client.get("/mcp", headers={"X-Forwarded-For": "1.2.3.4"})
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("retry-after", blocked.headers)
        # Different IP is unaffected.
        self.assertEqual(client.get("/mcp", headers={"X-Forwarded-For": "5.6.7.8"}).status_code, 200)


class TestHttpHealthEndpoints(unittest.TestCase):
    def test_create_app_fails_closed_without_auth(self) -> None:
        insecure_settings = replace(
            server.settings,
            mcp_auth_token="",
            mcp_auth_jwt_secret="",
            mcp_auth_jwks_url="",
        )
        with patch.object(server, "settings", insecure_settings), self.assertRaises(ValueError):
            server.create_app()

    def test_health_and_ready_endpoints(self) -> None:
        secure_settings = replace(
            server.settings,
            mcp_auth_token=STRONG_TOKEN,
            require_https=False,
        )
        with patch.object(server, "settings", secure_settings):
            app = server.create_app()
        client = TestClient(app)

        health_resp = client.get("/health")
        self.assertEqual(health_resp.status_code, 200)
        self.assertEqual(health_resp.json()["status"], "ok")

        with patch("server.check_database_connection", AsyncMock(return_value=996)):
            ready_resp = client.get("/ready")
            self.assertEqual(ready_resp.status_code, 200)
            self.assertEqual(ready_resp.json()["total_records"], 996)

        with patch("server.check_database_connection", AsyncMock(side_effect=DatabaseError("db down"))):
            unready_resp = client.get("/ready")
            self.assertEqual(unready_resp.status_code, 503)
            self.assertEqual(unready_resp.json()["status"], "unavailable")

    def test_stateless_http_across_separate_app_instances(self) -> None:
        secure_settings = replace(
            server.settings,
            mcp_auth_token=STRONG_TOKEN,
            require_https=False,
        )
        headers = {
            "Authorization": f"Bearer {STRONG_TOKEN}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        init_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1.0"},
            },
        }
        list_payload = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}

        with patch.object(server, "settings", secure_settings):
            with TestClient(server.create_app()) as c1:
                r1 = c1.post("/mcp", json=init_payload, headers=headers)
                self.assertEqual(r1.status_code, 200, r1.text)
            with TestClient(server.create_app()) as c2:
                r2 = c2.post("/mcp", json=list_payload, headers=headers)
                self.assertEqual(r2.status_code, 200, r2.text)
                self.assertIn("get_asset_summary", r2.text)

    def test_ready_applies_https_and_rate_limit_while_open_for_probes(self) -> None:
        hardened = replace(
            server.settings,
            mcp_auth_token=STRONG_TOKEN,
            require_https=True,
            rate_limit_rpm=2,
        )
        with (
            patch.object(server, "settings", hardened),
            patch("server.check_database_connection", AsyncMock(return_value=996)),
        ):
            client = TestClient(server.create_app())
            # Plain HTTP is rejected on /ready
            self.assertEqual(client.get("/ready").status_code, 403)
            # HTTPS probe succeeds without Bearer token
            https_headers = {"X-Forwarded-Proto": "https", "X-Forwarded-For": "10.0.0.5"}
            self.assertEqual(client.get("/ready", headers=https_headers).status_code, 200)
            self.assertEqual(client.get("/ready", headers=https_headers).status_code, 200)
            # 3rd request within window is rate-limited
            limited = client.get("/ready", headers=https_headers)
            self.assertEqual(limited.status_code, 429)
            self.assertIn("retry-after", limited.headers)

    def test_oauth_protected_resource_metadata_is_not_exposed_for_static_bearer(self) -> None:
        secure_settings = replace(
            server.settings,
            mcp_auth_token=STRONG_TOKEN,
            require_https=False,
        )
        with patch.object(server, "settings", secure_settings):
            client = TestClient(server.create_app())
            resp = client.get("/.well-known/oauth-protected-resource")
            self.assertEqual(resp.status_code, 401)
            self.assertEqual(resp.headers.get("www-authenticate"), "Bearer")


if __name__ == "__main__":
    unittest.main()
