"""Cloud-mode authentication regression tests."""
import os
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import server


class CloudApiAuthTests(unittest.IsolatedAsyncioTestCase):
    async def _call(self, path, authorization=""):
        request = SimpleNamespace(
            url=SimpleNamespace(path=path),
            headers={"authorization": authorization} if authorization else {},
        )
        async def call_next(_request):
            return "passed"
        return await server.require_cloud_api_token(request, call_next)

    async def test_cloud_api_rejects_missing_and_invalid_bearer_tokens(self):
        with patch.dict(os.environ, {"SLN_CLOUD_MODE": "1", "SLN_API_TOKEN": "x" * 40}):
            missing = await self._call("/api/browser/capabilities")
            invalid = await self._call("/api/browser/capabilities", "Bearer wrong")
        self.assertEqual(missing.status_code, 401)
        self.assertEqual(invalid.status_code, 401)
        self.assertEqual(missing.headers.get("www-authenticate"), "Bearer")

    async def test_cloud_api_accepts_configured_bearer_token(self):
        token = "t" * 48
        with patch.dict(os.environ, {"SLN_CLOUD_MODE": "true", "SLN_API_TOKEN": token}):
            result = await self._call("/api/browser/capabilities", f"Bearer {token}")
        self.assertEqual(result, "passed")

    async def test_cloud_api_fails_closed_when_token_is_missing_or_weak(self):
        with patch.dict(os.environ, {"SLN_CLOUD_MODE": "1"}, clear=True):
            result = await self._call("/api/agent/start")
        self.assertEqual(result.status_code, 503)

    async def test_health_probe_remains_public_in_cloud_mode(self):
        with patch.dict(os.environ, {"SLN_CLOUD_MODE": "1", "SLN_API_TOKEN": "t" * 48}):
            result = await self._call("/api/health")
        self.assertEqual(result, "passed")


    async def test_browser_workspace_and_docs_are_protected_in_cloud_mode(self):
        with patch.dict(os.environ, {"SLN_CLOUD_MODE": "1", "SLN_API_TOKEN": "t" * 48}):
            home = await self._call("/")
            static = await self._call("/static/index.html")
            docs = await self._call("/docs")
        self.assertEqual(home.status_code, 401)
        self.assertEqual(static.status_code, 401)
        self.assertEqual(docs.status_code, 401)

    async def test_local_development_mode_remains_unchanged(self):
        with patch.dict(os.environ, {}, clear=True):
            result = await self._call("/api/browser/capabilities")
        self.assertEqual(result, "passed")


if __name__ == "__main__":
    unittest.main()
