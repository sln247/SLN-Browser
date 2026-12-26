"""Tests for the optional TinyFish TinyAgent adapter."""
import os
import unittest
from unittest.mock import Mock, patch

from fastapi import HTTPException

from tinyfish_agent import prepare_tinyfish_request, run_tinyfish_agent, stream_tinyfish_agent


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


import requests


    @patch.dict(os.environ, {}, clear=True)
    def test_stream_preflight_rejects_missing_api_key(self):
        with self.assertRaises(HTTPException) as raised:
            prepare_tinyfish_request("https://example.com", "Read the page")
        self.assertEqual(raised.exception.status_code, 503)

    @patch("tinyfish_agent.validate_public_url", side_effect=lambda url: url)
    @patch.dict(os.environ, {"TINYFISH_API_KEY": "sk-tinyfish-test"})
    def test_stream_preflight_returns_validated_url_and_server_key(self, _validate):
        url, key = prepare_tinyfish_request("https://example.com", "Read the page")
        self.assertEqual(url, "https://example.com")
        self.assertEqual(key, "sk-tinyfish-test")

    @patch("tinyfish_agent.requests.post")
    def test_stream_yields_progress_before_terminal_result(self, post):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.raise_for_status.return_value = None
        response.iter_lines.return_value = [
            'data: {"type":"STARTED","run_id":"run-1"}',
            "",
            'data: {"type":"PROGRESS","run_id":"run-1","purpose":"Clicking submit"}',
            "",
            'data: {"type":"COMPLETE","run_id":"run-1","status":"COMPLETED","result":{"ok":true}}',
            "",
        ]
        post.return_value = response

        frames = list(stream_tinyfish_agent("https://example.com", "Submit", "sk-tinyfish-test"))
        self.assertEqual(len(frames), 3)
        self.assertIn('"type":"STARTED"', frames[0])
        self.assertIn('"purpose":"Clicking submit"', frames[1])
        self.assertIn('"type":"COMPLETE"', frames[2])
        self.assertEqual(post.call_args.kwargs["headers"]["X-API-Key"], "sk-tinyfish-test")

    @patch("tinyfish_agent.requests.post", side_effect=requests.Timeout)
    def test_stream_converts_timeout_to_sse_error(self, post):
        frames = list(stream_tinyfish_agent("https://example.com", "Read", "sk-tinyfish-test"))
        self.assertEqual(len(frames), 1)
        self.assertIn('"type":"ERROR"', frames[0])


if __name__ == "__main__":
    unittest.main()
