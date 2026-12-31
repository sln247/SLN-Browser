"""Regression tests for the read-only Streamable HTTP MCP server."""

import os
import unittest
from unittest.mock import patch

import httpx
from mcp import Client

import mcp_server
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


class _FakeBrowserSession:
    id = "session-test"

    def open(self, url):
        return {
            "session_id": self.id,
            "url": url,
            "title": "Example",
            "document_type": "html",
            "engine": "fake",
            "text": "Read-only evidence",
            "links": [],
            "forms": [{"fields": [{"name": "password", "value": "not-returned"}]}],
        }

    def snapshot(self):
        return self.open("https://example.com/")


class MCPProtocolRoundTripTests(unittest.IsolatedAsyncioTestCase):
    async def test_client_lists_and_calls_read_only_tools(self):
        fake = _FakeBrowserSession()
        with patch("mcp_server.get_session", return_value=fake), patch(
            "mcp_server.close_session", return_value=True
        ):
            async with Client(mcp) as client:
                listing = await client.list_tools()
                names = {tool.name for tool in listing.tools}
                self.assertEqual(names, {"browser_open", "browser_snapshot", "browser_close"})

                opened = await client.call_tool("browser_open", {"url": "https://example.com/"})
                self.assertFalse(opened.is_error)
                self.assertIn("Read-only evidence", repr(opened))
                self.assertNotIn("not-returned", repr(opened))

                snapshot = await client.call_tool(
                    "browser_snapshot", {"session_id": "session-test"}
                )
                self.assertFalse(snapshot.is_error)
                self.assertIn("Example", repr(snapshot))

                closed = await client.call_tool(
                    "browser_close", {"session_id": "session-test"}
                )
                self.assertFalse(closed.is_error)
                self.assertIn("True", repr(closed))


class MCPHttpTransportSecurityTests(unittest.IsolatedAsyncioTestCase):
    async def test_asgi_transport_enforces_bearer_and_host_allowlist(self):
        token = "m" * 48
        with patch.dict(os.environ, {"SLN_MCP_TOKEN": token}):
            async with mcp.session_manager.run():
                transport = httpx.ASGITransport(app=mcp_server.app)
                async with httpx.AsyncClient(
                    transport=transport,
                    base_url="http://localhost:8001",
                ) as client:
                    health = await client.get("/health")
                    missing_auth = await client.get(
                        "/mcp", headers={"Host": "localhost:8001"}
                    )
                    invalid_host = await client.get(
                        "/mcp",
                        headers={
                            "Host": "attacker.example",
                            "Authorization": f"Bearer {token}",
                        },
                    )
                    allowed_host = await client.get(
                        "/mcp",
                        headers={
                            "Host": "localhost:8001",
                            "Authorization": f"Bearer {token}",
                        },
                    )

        self.assertEqual(health.status_code, 200)
        self.assertEqual(missing_auth.status_code, 401)
        self.assertEqual(invalid_host.status_code, 421)
        self.assertNotEqual(allowed_host.status_code, 421)
        self.assertNotEqual(allowed_host.status_code, 401)


class MCPServerContractTests(unittest.IsolatedAsyncioTestCase):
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
