"""Regression tests for browser form response handling."""

import unittest
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup

from browser_engine import BrowserSession, _sessions, close_session, get_session


class BrowserFormResponseTests(unittest.TestCase):

    def _make_session(self, content_type, body):
        session = BrowserSession()
        session.url = "https://example.com/form"
        session.soup = BeautifulSoup(
            '<form action="/post" method="post">'
            '<input name="q" value="old">'
            '</form>',
            "html.parser",
        )

        response = Mock()
        response.is_redirect = False
        response.is_permanent_redirect = False
        response.headers = {"content-type": content_type}
        response.url = "https://example.com/post"
        response.encoding = "utf-8"
        response.iter_content.return_value = [body]
        session.http.post = Mock(return_value=response)
        return session

    @patch("browser_engine.validate_public_url", side_effect=lambda url: url)
    def test_json_form_response(self, _validate):
        session = self._make_session(
            "application/json; charset=utf-8",
            b'{"success":true,"message":"Form received"}',
        )

        result = session.submit_form(0, {"q": "test"})

        self.assertEqual(result["document_type"], "json")
        self.assertIn('"success": true', result["text"])
        self.assertIn("Form received", result["text"])
        self.assertEqual(result["links"], [])
        self.assertEqual(result["forms"], [])

    @patch("browser_engine.validate_public_url", side_effect=lambda url: url)
    def test_vendor_json_response(self, _validate):
        session = self._make_session(
            "application/vnd.example+json",
            b'{"status":"ok"}',
        )

        result = session.submit_form(0, {})

        self.assertEqual(result["document_type"], "json")
        self.assertIn('"status": "ok"', result["text"])

    @patch("browser_engine.validate_public_url", side_effect=lambda url: url)
    def test_html_form_response_still_works(self, _validate):
        session = self._make_session(
            "text/html; charset=utf-8",
            b"<html><head><title>Success</title></head>"
            b"<body>Form submitted</body></html>",
        )

        result = session.submit_form(0, {})

        self.assertEqual(result["document_type"], "html")
        self.assertEqual(result["title"], "Success")
        self.assertIn("Form submitted", result["text"])


class BrowserSessionLifecycleTests(unittest.TestCase):
    def tearDown(self):
        for session in list(_sessions.values()):
            session.close()
        _sessions.clear()

    def test_close_session_removes_and_closes_http_session(self):
        session = BrowserSession()
        session.http = Mock()
        _sessions[session.id] = session

        self.assertTrue(close_session(session.id))
        self.assertNotIn(session.id, _sessions)
        session.http.close.assert_called_once_with()

    def test_close_unknown_session_returns_false(self):
        self.assertFalse(close_session("missing-session"))

    def test_session_capacity_eviction_closes_oldest_session(self):
        first = BrowserSession()
        first.http = Mock()
        _sessions[first.id] = first
        for _ in range(30):
            get_session()

        self.assertNotIn(first.id, _sessions)
        first.http.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
