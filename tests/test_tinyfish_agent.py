"""Tests for the optional TinyFish TinyAgent adapter."""
import os
import unittest
from unittest.mock import Mock, patch

from fastapi import HTTPException

from tinyfish_agent import run_tinyfish_agent


class TinyFishAgentTests(unittest.TestCase):
    @patch.dict(os.environ, {}, clear=True)
    def test_missing_api_key_returns_service_unavailable(self):
        with self.assertRaises(HTTPException) as raised:
            run_tinyfish_agent("https://example.com", "Read the page")
        self.assertEqual(raised.exception.status_code, 503)

    @patch("tinyfish_agent.validate_public_url", side_effect=lambda url: url)
    @patch("tinyfish_agent.requests.post")
    @patch.dict(os.environ, {"TINYFISH_API_KEY": "sk-tinyfish-test"})
    def test_complete_sse_event_returns_result(self, post, _validate):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.raise_for_status.return_value = None
        response.iter_lines.return_value = [
            'data: {"type":"STEP","status":"RUNNING","message":"Opened page"}',
            "",
            'data: {"type":"COMPLETE","run_id":"run-123","status":"COMPLETED","result":{"title":"Example"}}',
            "",
        ]
        post.return_value = response

        result = run_tinyfish_agent("https://example.com", "Read the page")

        self.assertEqual(result["provider"], "tinyfish_tinyagent")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["run_id"], "run-123")
        self.assertEqual(result["result"], {"title": "Example"})
        self.assertEqual(result["events"][0]["type"], "STEP")
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://agent.tinyfish.ai/v1/automation/run-sse")
        self.assertEqual(kwargs["headers"]["X-API-Key"], "sk-tinyfish-test")
        self.assertEqual(kwargs["json"], {"url": "https://example.com", "goal": "Read the page"})

    @patch("tinyfish_agent.validate_public_url", side_effect=lambda url: url)
    @patch("tinyfish_agent.requests.post")
    @patch.dict(os.environ, {"TINYFISH_API_KEY": "sk-tinyfish-test"})
    def test_error_event_is_reported(self, post, _validate):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.raise_for_status.return_value = None
        response.iter_lines.return_value = [
            'data: {"type":"ERROR","status":"FAILED","message":"blocked"}',
            "",
        ]
        post.return_value = response

        with self.assertRaises(HTTPException) as raised:
            run_tinyfish_agent("https://example.com", "Read the page")
        self.assertEqual(raised.exception.status_code, 502)

    @patch("tinyfish_agent.validate_public_url", side_effect=lambda url: url)
    @patch("tinyfish_agent.requests.post")
    @patch.dict(os.environ, {"TINYFISH_API_KEY": "sk-tinyfish-test"})
    def test_stream_without_terminal_event_fails(self, post, _validate):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.raise_for_status.return_value = None
        response.iter_lines.return_value = ['data: {"type":"STEP","status":"RUNNING"}', ""]
        post.return_value = response

        with self.assertRaises(HTTPException) as raised:
            run_tinyfish_agent("https://example.com", "Read the page")
        self.assertEqual(raised.exception.status_code, 502)


    @patch("tinyfish_agent.validate_public_url", side_effect=lambda url: url)
    @patch("tinyfish_agent.requests.post")
    @patch.dict(os.environ, {"TINYFISH_API_KEY": "sk-tinyfish-test"})
    def test_complete_event_with_failed_status_is_reported(self, post, _validate):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.raise_for_status.return_value = None
        response.iter_lines.return_value = [
            'data: {"type":"COMPLETE","run_id":"run-failed","status":"FAILED","error":{"message":"site blocked"}}',
            "",
        ]
        post.return_value = response

        with self.assertRaises(HTTPException) as raised:
            run_tinyfish_agent("https://example.com", "Read the page")
        self.assertEqual(raised.exception.status_code, 502)
        self.assertIn("site blocked", raised.exception.detail)

    @patch("tinyfish_agent.validate_public_url", side_effect=lambda url: url)
    @patch("tinyfish_agent.requests.post")
    @patch.dict(os.environ, {"TINYFISH_API_KEY": "sk-tinyfish-test"})
    def test_progress_event_uses_official_purpose_field(self, post, _validate):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.raise_for_status.return_value = None
        response.iter_lines.return_value = [
            'data: {"type":"PROGRESS","run_id":"run-123","purpose":"Clicking submit button"}',
            "",
            'data: {"type":"COMPLETE","run_id":"run-123","status":"COMPLETED","result":{"ok":true}}',
            "",
        ]
        post.return_value = response

        result = run_tinyfish_agent("https://example.com", "Submit the form")
        self.assertEqual(result["events"][0]["message"], "Clicking submit button")


if __name__ == "__main__":
    unittest.main()
