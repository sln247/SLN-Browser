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
        self.assertIn("SLN_BROWSER_CDP_ENDPOINT", status["reason"])

    def test_backend_is_available_only_when_package_and_endpoint_exist(self):
        with patch.dict(
            os.environ,
            {"SLN_BROWSER_CDP_ENDPOINT": "http://127.0.0.1:9222"},
            clear=True,
        ), patch.object(backend, "async_playwright", object()):
            status = backend.interactive_browser_status()
        self.assertTrue(status["available"])
        self.assertNotIn("127.0.0.1", str(status))

    def test_cdp_endpoint_accepts_local_http_and_websocket_endpoints(self):
        self.assertEqual(
            backend.validate_cdp_endpoint("http://127.0.0.1:9222"),
            "http://127.0.0.1:9222",
        )
        self.assertEqual(
            backend.validate_cdp_endpoint("ws://[::1]:9222/devtools/browser/test"),
            "ws://[::1]:9222/devtools/browser/test",
        )
        self.assertEqual(
            backend.validate_cdp_endpoint("http://localhost:9222"),
            "http://localhost:9222",
        )

    def test_cdp_endpoint_rejects_remote_hosts_and_non_loopback_ips(self):
        for endpoint in (
            "http://example.com:9222",
            "http://192.168.1.10:9222",
            "http://8.8.8.8:9222",
            "ws://[::2]:9222/devtools/browser/test",
        ):
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(HTTPException) as caught:
                    backend.validate_cdp_endpoint(endpoint)
                self.assertEqual(caught.exception.status_code, 503)

    def test_cdp_endpoint_rejects_credentials_bad_schemes_and_invalid_ports(self):
        for endpoint in (
            "http://user:pass@127.0.0.1:9222",
            "https://127.0.0.1:9222",
            "file:///tmp/chrome",
            "http://127.0.0.1",
            "http://127.0.0.1:99999",
            "http://127.0.0.1:9222#fragment",
        ):
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(HTTPException):
                    backend.validate_cdp_endpoint(endpoint)

    def test_invalid_cdp_endpoint_disables_capability_without_exposing_endpoint(self):
        with patch.dict(
            os.environ,
            {"SLN_BROWSER_CDP_ENDPOINT": "http://192.168.1.10:9222"},
            clear=True,
        ), patch.object(backend, "async_playwright", object()):
            status = backend.interactive_browser_status()
        self.assertFalse(status["available"])
        self.assertIn("loopback", status["reason"])
        self.assertNotIn("192.168.1.10", str(status))

    def test_invalid_cdp_endpoint_is_rejected_before_playwright_start(self):
        class PlaywrightMustNotStart:
            def __call__(self):
                raise AssertionError("Playwright must not start for a remote CDP endpoint")

        with patch.dict(
            os.environ,
            {"SLN_BROWSER_CDP_ENDPOINT": "http://example.com:9222"},
            clear=True,
        ), patch.object(backend, "async_playwright", PlaywrightMustNotStart()):
            with self.assertRaises(HTTPException) as caught:
                asyncio.run(backend._get_browser())
        self.assertEqual(caught.exception.status_code, 503)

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

    def test_sync_bridge_runs_playwright_coroutines_on_one_dedicated_thread(self):
        import threading

        async def thread_name():
            return threading.current_thread().name

        self.assertEqual(
            backend.run_browser_coroutine(thread_name(), timeout=5),
            "sln-playwright-loop",
        )
        backend.stop_browser_loop()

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

    def test_sensitive_fields_cannot_be_filled_even_with_confirmation(self):
        class FakeLocator:
            @property
            def first(self):
                return self

            async def evaluate(self, script):
                return {"tag": "INPUT", "type": "password", "autocomplete": "current-password"}

            async def fill(self, value, timeout=None):
                raise AssertionError("Sensitive field must never be filled")

        class FakePage:
            def locator(self, selector):
                return FakeLocator()

        class FakeSession:
            lock = asyncio.Lock()
            page = FakePage()
            last_used = 0

        with patch.object(backend, "_get_session", return_value=FakeSession()):
            with self.assertRaises(HTTPException) as caught:
                asyncio.run(backend.fill_interactive(
                    "session-123", "input[type=password]", "secret", confirmed=True
                ))
        self.assertEqual(caught.exception.status_code, 403)

    def test_native_cdp_mode_uses_optional_direct_backend_status(self):
        import native_cdp_backend

        expected = {
            "id": "playwright_cdp",
            "name": "SLN Interactive (Native CDP)",
            "available": True,
            "reason": "",
            "capabilities": ["javascript", "navigate"],
        }
        with patch.dict(
            os.environ,
            {
                "SLN_BROWSER_CDP_ENGINE": "native",
                "SLN_BROWSER_CDP_ENDPOINT": "http://127.0.0.1:9222",
            },
            clear=True,
        ), patch.object(native_cdp_backend, "native_cdp_status", return_value=expected):
            self.assertEqual(backend.interactive_browser_status(), expected)

    def test_sensitive_authentication_and_payment_fields_are_detected(self):
        self.assertTrue(backend.is_sensitive_field({"type": "password"}))
        self.assertTrue(backend.is_sensitive_field({"autocomplete": "one-time-code"}))
        self.assertTrue(backend.is_sensitive_field({"autocomplete": "cc-number"}))
        self.assertTrue(backend.is_sensitive_field({"placeholder": "Credit card number"}))
        self.assertTrue(backend.is_sensitive_field({"name": "cc_number"}))
        self.assertTrue(backend.is_sensitive_field({"placeholder": "CVV2"}))
        self.assertTrue(backend.is_sensitive_field({"aria_label": "Security code"}))
        self.assertFalse(backend.is_sensitive_field({
            "type": "search", "name": "q", "placeholder": "Search the web"
        }))

    def test_capabilities_endpoint_reports_local_and_optional_engines(self):
        import server

        with patch("server.interactive_browser_status", return_value={
            "id": "playwright_cdp",
            "name": "SLN Interactive (Playwright/CDP)",
            "available": False,
            "reason": "not configured",
            "capabilities": ["javascript", "navigate"],
        }):
            payload = server.browser_capabilities()
        self.assertEqual(payload["default_engine"], "http")
        self.assertTrue(payload["engines"][0]["available"])
        self.assertFalse(payload["engines"][1]["available"])

    def test_interactive_control_rejects_non_loopback_clients(self):
        from types import SimpleNamespace
        import server

        remote_request = SimpleNamespace(
            client=SimpleNamespace(host="10.0.0.8"),
            headers={},
        )
        with self.assertRaises(HTTPException) as caught:
            server.require_loopback_browser_client(remote_request)
        self.assertEqual(caught.exception.status_code, 403)

    def test_screenshot_request_model_requires_only_session_id(self):
        import server

        payload = server.InteractiveBrowserSessionRequest(session_id="session-123")
        self.assertEqual(payload.session_id, "session-123")


if __name__ == "__main__":
    unittest.main()
