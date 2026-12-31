"""MCP SDK Host/DNS-rebinding transport security tests."""

import unittest

from starlette.requests import Request
from mcp.server.transport_security import TransportSecurityMiddleware

from mcp_server import transport_security


class TestMCPTransportSecurity(unittest.IsolatedAsyncioTestCase):
    async def _validate_host(self, host):
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "method": "GET",
            "path": "/mcp",
            "raw_path": b"/mcp",
            "query_string": b"",
            "headers": [(b"host", host.encode("latin-1"))],
            "server": ("localhost", 8001),
            "client": ("127.0.0.1", 50000),
            "scheme": "http",
        }
        request = Request(scope)
        middleware = TransportSecurityMiddleware(transport_security)
        return await middleware.validate_request(request)

    async def test_unlisted_host_is_rejected(self):
        response = await self._validate_host("attacker.example")
        self.assertIsNotNone(response)
        self.assertEqual(response.status_code, 421)

    async def test_exact_loopback_host_is_allowed(self):
        response = await self._validate_host("localhost:8001")
        self.assertIsNone(response)


if __name__ == "__main__":
    unittest.main()
