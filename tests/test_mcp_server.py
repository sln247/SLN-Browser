"""Tests for the read-only MCP service boundary."""

import os
import unittest
from unittest.mock import patch

from mcp_server import MCPBearerAuthMiddleware, _public_snapshot


class McpBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def _request(self, authorization="", path="/mcp"):
        seen = []

        async def inner(scope, receive, send):
            seen.append("called")
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        middleware = MCPBearerAuthMiddleware(inner)
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "method": "POST",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [(b"host", b"localhost:8001")] + (
                [(b"authorization", authorization.encode())] if authorization else []
            ),
            "server": ("localhost", 8001),
            "client": ("127.0.0.1", 50000),
            "scheme": "http",
        }
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        await middleware(scope, receive, send)
        status = next((item["status"] for item in sent if item["type"] == "http.response.start"), None)
        return status, seen, sent

    async def test_mcp_rejects_missing_and_invalid_bearer(self):
        with patch.dict(os.environ, {"SLN_MCP_TOKEN": "s" * 48}):
            missing = await self._request()
            invalid = await self._request("Bearer invalid")
        self.assertEqual(missing[0], 401)
        self.assertEqual(invalid[0], 401)
        self.assertEqual(missing[1], [])
        start = next(item for item in missing[2] if item["type"] == "http.response.start")
        self.assertIn((b"www-authenticate", b"Bearer"), start["headers"])

    async def test_mcp_fails_closed_without_strong_token(self):
        with patch.dict(os.environ, {}, clear=True):
            result = await self._request("Bearer " + "s" * 48)
        self.assertEqual(result[0], 503)
        self.assertEqual(result[1], [])

    async def test_valid_token_reaches_mcp_transport(self):
        token = "s" * 48
        with patch.dict(os.environ, {"SLN_MCP_TOKEN": token}):
            result = await self._request("Bearer " + token)
        self.assertEqual(result[0], 204)
        self.assertEqual(result[1], ["called"])

    async def test_health_is_public_but_mcp_is_not(self):
        with patch.dict(os.environ, {}, clear=True):
            health = await self._request(path="/health")
            mcp = await self._request(path="/mcp")
        self.assertEqual(health[0], 204)
        self.assertEqual(mcp[0], 503)

    def test_snapshot_omits_forms_and_bounds_page_content(self):
        result = _public_snapshot({
            "session_id": "session", "url": "https://example.com/", "title": "Title",
            "text": "x" * 20000,
            "links": [{"index": 0, "text": "Next", "url": "https://example.com/next"}],
            "forms": [{"fields": [{"name": "password", "value": "secret"}]}],
            "document_type": "html", "engine": "test",
        })
        self.assertEqual(len(result["text"]), 12000)
        self.assertNotIn("forms", result)
        self.assertNotIn("password", str(result))


if __name__ == "__main__":
    unittest.main()
