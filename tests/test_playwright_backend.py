import asyncio
import os
import unittest
from unittest.mock import patch

from fastapi import HTTPException

import playwright_backend as backend


class PlaywrightBackendCapabilityTests(unittest.TestCase):
    def test_backend_is_unavailable_without_optional_package(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(backend, "async_playwright", None):
            status = backend.interactive_browser_status()
        self.assertFalse(status["available"])
        self.assertIn("Playwright", status["reason"])

    def test_backend_is_unavailable_without_cdp_endpoint(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(backend, "async_playwright", object()):
            status = backend.interactive_browser_status()
        self.assertFalse(status["available"])
        self.assertIn("CDP endpoint", status["reason"])

    def test_backend_is_available_only_when_package_and_endpoint_exist(self):
        with patch.dict(
            os.environ,
            {"SLN_BROWSER_CDP_ENDPOINT": "http://127.0.0.1:9222"},
            clear=True,
        ), patch.object(backend, "async_playwright", object()):
            status = backend.interactive_browser_status()
        self.assertTrue(status["available"])
        self.assertNotIn("127.0.0.1", str(status))

    def test_private_url_is_rejected_before_browser_connect(self):
        with patch.dict(
            os.environ,
            {"SLN_BROWSER_CDP_ENDPOINT": "http://127.0.0.1:9222"},
            clear=True,
        ), patch.object(backend, "async_playwright", object()):
            with self.assertRaises(HTTPException) as caught:
                asyncio.run(backend.create_interactive_session("http://127.0.0.1"))
        self.assertEqual(caught.exception.status_code, 400)

    def test_missing_optional_package_returns_service_unavailable(self):
        with patch.dict(
            os.environ,
            {"SLN_BROWSER_CDP_ENDPOINT": "http://127.0.0.1:9222"},
            clear=True,
        ), patch.object(backend, "async_playwright", None), patch.object(
            backend, "validate_public_url", return_value="https://example.com"
        ):
            with self.assertRaises(HTTPException) as caught:
                asyncio.run(backend.create_interactive_session("https://example.com"))
        self.assertEqual(caught.exception.status_code, 503)

    def test_selector_validation_rejects_empty_and_oversized_selectors(self):
        with self.assertRaises(HTTPException):
            backend.validate_selector("   ")
        with self.assertRaises(HTTPException):
            backend.validate_selector("a" * (backend.MAX_SELECTOR_LENGTH + 1))
        self.assertEqual(backend.validate_selector("input[name=q]"), "input[name=q]")

    def test_mutating_controls_require_confirmation(self):
        self.assertTrue(backend.is_mutating_control({
            "tag": "BUTTON", "type": "submit", "in_form": True, "text": "Search"
        }))
        self.assertTrue(backend.is_mutating_control({
            "tag": "BUTTON", "type": "button", "in_form": False, "text": "Delete account"
        }))
        self.assertFalse(backend.is_mutating_control({
            "tag": "A", "type": "", "in_form": False, "text": "Read more"
        }))

    def test_capabilities_endpoint_reports_local_and_optional_engines(self):
        from fastapi.testclient import TestClient
        from server import app

        with patch("server.interactive_browser_status", return_value={
            "id": "playwright_cdp",
            "name": "SLN Interactive (Playwright/CDP)",
            "available": False,
            "reason": "not configured",
            "capabilities": ["javascript", "navigate"],
        }):
            client = TestClient(app, client=("127.0.0.1", 12345))
            response = client.get("/api/browser/capabilities")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["default_engine"], "http")
        self.assertTrue(payload["engines"][0]["available"])
        self.assertFalse(payload["engines"][1]["available"])

    def test_interactive_control_routes_reject_non_loopback_clients(self):
        from fastapi.testclient import TestClient
        from server import app

        client = TestClient(app, client=("10.0.0.8", 12345))
        response = client.post(
            "/api/browser/interactive/navigate",
            json={"url": "https://example.com"},
        )
        self.assertEqual(response.status_code, 403)

    def test_screenshot_route_uses_session_only_payload(self):
        from fastapi.testclient import TestClient
        from server import app

        client = TestClient(app, client=("127.0.0.1", 12345))
        response = client.post(
            "/api/browser/interactive/screenshot",
            json={"session_id": "missing-session"},
        )
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
