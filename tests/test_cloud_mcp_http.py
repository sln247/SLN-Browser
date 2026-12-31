"""ASGI-level MCP HTTP authentication and Host validation tests."""

import os
import unittest
from unittest.mock import patch

import httpx

import mcp_server
from mcp_server import mcp


class TestMCPHttpTransportSecurity(unittest.IsolatedAsyncioTestCase):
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


if __name__ == "__main__":
    unittest.main()
