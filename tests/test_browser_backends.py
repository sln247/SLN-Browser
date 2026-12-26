import unittest
from unittest.mock import Mock, patch

from fastapi import HTTPException

import browser_backends


class BrowserBackendContractTests(unittest.TestCase):
    def test_factory_returns_only_supported_sln_engines(self):
        self.assertIsInstance(
            browser_backends.get_browser_backend("local"),
            browser_backends.LocalHTTPBrowserBackend,
        )
        self.assertIsInstance(
            browser_backends.get_browser_backend("playwright_cdp"),
            browser_backends.PlaywrightCDPBrowserBackend,
        )
        with self.assertRaises(ValueError):
            browser_backends.get_browser_backend("tinyfish")

    def test_local_backend_declares_read_only_http_capabilities(self):
        backend = browser_backends.get_browser_backend("local")
        self.assertEqual(backend.engine_id, "local")
        self.assertFalse(backend.supports_scroll)
        with self.assertRaises(HTTPException) as caught:
            backend.scroll_page("a" * 32, 500)
        self.assertEqual(caught.exception.status_code, 400)

    def test_local_backend_delegates_navigation_and_link_click(self):
        page = {"session_id": "local-session", "url": "https://example.com"}
        session = Mock()
        session.open.return_value = page
        session.click.return_value = {"url": "https://example.com/about"}
        backend = browser_backends.LocalHTTPBrowserBackend()
        with patch.object(browser_backends, "get_session", return_value=session) as get:
            self.assertEqual(backend.open_page("https://example.com"), page)
            get.assert_called_once_with()
            self.assertEqual(backend.click_link("local-session", 0)["url"], "https://example.com/about")
            get.assert_called_with("local-session")
            session.open.assert_called_once_with("https://example.com")
            session.click.assert_called_once_with(0)

    def test_local_backend_closes_agent_owned_http_session(self):
        backend = browser_backends.LocalHTTPBrowserBackend()
        with patch("browser_backends.close_session", return_value=True) as close:
            self.assertTrue(backend.close_session("local-session"))
        close.assert_called_once_with("local-session")

    def test_local_backend_rejects_arbitrary_field_filling(self):
        backend = browser_backends.LocalHTTPBrowserBackend()
        with self.assertRaises(HTTPException) as caught:
            backend.fill_field("a" * 32, "#q", "hello")
        self.assertEqual(caught.exception.status_code, 400)

    def test_local_backend_rejects_form_submission(self):
        backend = browser_backends.LocalHTTPBrowserBackend()
        with self.assertRaises(HTTPException) as caught:
            backend.submit_form("a" * 32, "#send", True, {})
        self.assertEqual(caught.exception.status_code, 400)

    def test_interactive_backend_passes_exact_approved_form_details(self):
        page = {"url": "https://example.com/", "title": "Example"}
        details = {
            "page_url": "https://example.com/",
            "action_url": "https://example.com/submit",
            "method": "POST",
            "submit_label": "Send message",
        }
        backend = browser_backends.PlaywrightCDPBrowserBackend()
        with patch.object(browser_backends, "submit_form_interactive", return_value=None) as submit:
            with patch.object(browser_backends, "run_browser_coroutine", return_value=page) as run:
                result = backend.submit_form("b" * 32, "#send", True, details)
        self.assertEqual(result, page)
        submit.assert_called_once_with(
            "b" * 32, "#send", confirmed=True, expected_details=details
        )
        run.assert_called_once()
        self.assertEqual(run.call_args.kwargs["timeout"], 45)

    def test_interactive_backend_delegates_field_filling_without_confirmation(self):
        page = {"session_id": "f" * 32, "url": "https://example.com"}
        backend = browser_backends.PlaywrightCDPBrowserBackend()
        with patch.object(browser_backends, "fill_interactive", return_value=None) as fill:
            with patch.object(browser_backends, "run_browser_coroutine", return_value=page) as run:
                result = backend.fill_field("f" * 32, "#q", "hello")
        self.assertEqual(result, page)
        fill.assert_called_once_with("f" * 32, "#q", "hello", confirmed=False)
        run.assert_called_once()
        self.assertEqual(run.call_args.kwargs["timeout"], 20)

    def test_interactive_backend_closes_session_through_browser_loop(self):
        backend = browser_backends.PlaywrightCDPBrowserBackend()
        with patch.object(browser_backends, "run_browser_coroutine", return_value=True) as run:
            self.assertTrue(backend.close_session("interactive-session"))
        run.assert_called_once()
        self.assertEqual(run.call_args.kwargs["timeout"], 15)

    def test_interactive_backend_delegates_through_browser_loop(self):
        page = {"session_id": "interactive-session", "url": "https://example.com"}
        backend = browser_backends.PlaywrightCDPBrowserBackend()
        with patch.object(browser_backends, "run_browser_coroutine", return_value=page) as run:
            self.assertEqual(backend.open_page("https://example.com"), page)
            run.assert_called_once()
            self.assertEqual(run.call_args.kwargs["timeout"], 45)
        self.assertTrue(backend.supports_scroll)


if __name__ == "__main__":
    unittest.main()
