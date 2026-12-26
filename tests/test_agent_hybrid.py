"""Tests for the bounded Hybrid AI Planner."""
import os
import unittest
from unittest.mock import Mock, patch

import agent_hybrid


def api_response(output):
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"output": output}
    return response


class HybridPlannerTests(unittest.TestCase):
    def test_disabled_without_api_key(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(agent_hybrid.run_hybrid_agent("find something", lambda q, n: [], lambda u: {}))

    def test_model_selects_search_then_returns_answer(self):
        tool_call = {
            "type": "function_call", "name": "search_web",
            "call_id": "call_search_1", "arguments": '{"query":"বাংলাদেশ"}',
        }
        final = {
            "type": "message",
            "content": [{"type": "output_text", "text": "উৎসভিত্তিক উত্তর"}],
        }
        search_fn = Mock(return_value=[{
            "title": "বাংলাদেশ", "url": "https://example.com",
            "snippet": "তথ্য", "source": "Test",
        }])
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=[
                api_response([tool_call]), api_response([final])
            ]) as post:
                result = agent_hybrid.run_hybrid_agent("বাংলাদেশ সম্পর্কে জানাও", search_fn, lambda url: {})
        self.assertEqual(result["answer"], "উৎসভিত্তিক উত্তর")
        self.assertEqual(result["agent_mode"], "hybrid_ai")
        search_fn.assert_called_once_with("বাংলাদেশ", 5)
        self.assertEqual(post.call_count, 2)
        second_input = post.call_args_list[1].kwargs["json"]["input"]
        self.assertTrue(any(item.get("type") == "function_call_output" for item in second_input))
        self.assertFalse(post.call_args.kwargs["json"]["store"])

    def test_open_page_rejects_localhost_before_fetch(self):
        call = {
            "type": "function_call", "name": "open_page",
            "call_id": "call_open_1", "arguments": '{"url":"http://localhost/admin"}',
        }
        final = {"type": "message", "content":[{"type":"output_text","text":"লোকাল ঠিকানা পড়া হয়নি।"}]}
        open_fn = Mock()
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=[
                api_response([call]), api_response([final])
            ]):
                result = agent_hybrid.run_hybrid_agent("ওয়েবসাইটটি দেখো", lambda q, n: [], open_fn)
        open_fn.assert_not_called()
        self.assertEqual(result["answer"], "লোকাল ঠিকানা পড়া হয়নি।")
        self.assertEqual(result["steps"][0]["status"], "failed")

    def test_api_failure_requests_deterministic_fallback(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=agent_hybrid.requests.Timeout):
                self.assertIsNone(agent_hybrid.run_hybrid_agent("research", lambda q, n: [], lambda u: {}))


if __name__ == "__main__":
    unittest.main()
