"""Unit tests for pure ASGI BearerAuthMiddleware and HTTP health/ready routes."""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from auth import BearerAuthMiddleware
from database import DatabaseError
import server


class TestBearerAuthMiddleware(unittest.TestCase):
    def setUp(self) -> None:
        async def protected(_request):
            return JSONResponse({"ok": True})

        async def health(_request):
            return JSONResponse({"status": "ok"})

        async def ready(_request):
            return JSONResponse({"status": "ready"})

        app = Starlette(
            routes=[
                Route("/mcp", protected),
                Route("/health", health),
                Route("/ready", ready),
            ]
        )
        self.client = TestClient(BearerAuthMiddleware(app, token="super-secret-token"))

    def test_health_and_ready_bypass_auth(self) -> None:
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.get("/ready").status_code, 200)

    def test_missing_token_returns_401(self) -> None:
        resp = self.client.get("/mcp")
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.headers.get("www-authenticate"), "Bearer")

    def test_wrong_token_returns_401(self) -> None:
        resp = self.client.get("/mcp", headers={"Authorization": "Bearer wrong"})
        self.assertEqual(resp.status_code, 401)

    def test_valid_token_case_insensitive_scheme_succeeds(self) -> None:
        resp = self.client.get("/mcp", headers={"Authorization": "bearer super-secret-token"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"ok": True})


class TestHttpHealthEndpoints(unittest.TestCase):
    def test_health_and_ready_endpoints(self) -> None:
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


if __name__ == "__main__":
    unittest.main()
