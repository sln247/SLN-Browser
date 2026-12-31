"""Regression tests for the read-only Streamable HTTP MCP server."""

import os
import unittest
from unittest.mock import patch

from mcp_server import (
    MCPBearerAuthMiddleware,
    _mcp_allowed_hosts,
    _public_snapshot,
    mcp,
)


class MCPBearerMiddlewareTests(unittest.IsolatedAsyncioTestCase):
    async def _request(self, path, authorization=None):
        status = []
        async def endpoint(scope, receive, send):
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        headers = [(b"host", b"localhost:8001")]
        if authorization is not None:
            headers.append((b"authorization", authorization.encode("latin-1")))
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "method": "POST",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": headers,
            "server": ("localhost", 8001),
            "client": ("127.0.0.1", 50000),
            "scheme": "http",
        }
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}
        async def send(message):
            if message["type"] == "http.response.start":
                status.append(message["status"])
        middleware = MCPBearerAuthMiddleware(endpoint)
        await middleware(scope, receive, send)
        return status[0]

    async def test_missing_token_fails_closed(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(await self._request("/mcp"), 503)

    async def test_invalid_token_is_rejected(self):
        with patch.dict(os.environ, {"SLN_MCP_TOKEN": "x" * 48}):
            self.assertEqual(await self._request("/mcp", "Bearer wrong"), 401)

    async def test_valid_token_is_accepted(self):
        token = "m" * 48
        with patch.dict(os.environ, {"SLN_MCP_TOKEN": token}):
            self.assertEqual(await self._request("/mcp", f"Bearer {token}"), 204)

    async def test_health_is_public(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(await self._request("/health"), 204)


class MCPServerContractTests(unittest.TestCase):
    def test_cloud_mode_requires_explicit_mcp_host_allowlist(self):
        with patch.dict(os.environ, {"SLN_CLOUD_MODE": "1"}, clear=True):
            self.assertEqual(_mcp_allowed_hosts(), [])

    def test_local_host_allowlist_is_loopback_only(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                _mcp_allowed_hosts(),
                ["localhost:*", "127.0.0.1:*", "[::1]:*"],
            )

    def test_configured_host_allowlist_accepts_bare_and_port_hosts(self):
        with patch.dict(os.environ, {"SLN_MCP_ALLOWED_HOSTS": "browser.example.com"}):
            self.assertEqual(
                _mcp_allowed_hosts(),
                ["browser.example.com", "browser.example.com:*"],
            )

    def test_mcp_server_registers_only_three_read_only_tools(self):
        self.assertIsNotNone(mcp)
        self.assertEqual(
            {tool.name for tool in mcp._tool_manager.list_tools()},
            {"browser_open", "browser_snapshot", "browser_close"},
        )

    def test_public_snapshot_omits_forms_and_bounds_page_evidence(self):
        snapshot = _public_snapshot({
            "session_id": "s1",
            "url": "https://example.com/",
            "title": "Example",
            "text": "x" * 13000,
            "links": [{"index": 0, "text": "Home", "url": "https://example.com/"}],
            "forms": [{"fields": [{"name": "password", "value": "secret"}]}],
            "document_type": "html",
            "engine": "test",
        })
        self.assertEqual(len(snapshot["text"]), 12000)
        self.assertNotIn("forms", snapshot)
        self.assertNotIn("secret", repr(snapshot))


if __name__ == "__main__":
    unittest.main()
