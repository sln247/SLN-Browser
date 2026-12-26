"""Tests for optional OpenAI Agents SDK integration."""
import os
import unittest
from unittest.mock import Mock
from unittest.mock import patch

import agent_ai


class OptionalAgentTests(unittest.TestCase):
    def test_disabled_without_api_key(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(agent_ai.synthesize_findings(
                "Explain a topic", [{"title": "A", "url": "https://example.com", "snippet": "Evidence"}]
            ))

    def test_empty_findings_never_calls_provider(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}):
            self.assertIsNone(agent_ai.synthesize_findings("Explain a topic", []))

    def test_feature_flag_is_environment_only(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "secret"}, clear=True):
            self.assertTrue(agent_ai.openai_agent_enabled())
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(agent_ai.openai_agent_enabled())


    def test_responses_api_fallback_without_agents_sdk(self):
        payload = {
            "output": [{
                "type": "message",
                "content": [{"type": "output_text", "text": "উৎসভিত্তিক উত্তর"}],
            }]
        }
        response = Mock()
        response.json.return_value = payload
        response.raise_for_status.return_value = None
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.dict("sys.modules", {"agents": None}):
                with patch.object(agent_ai.requests, "post", return_value=response) as post:
                    answer = agent_ai.synthesize_findings(
                        "একটি বিষয় ব্যাখ্যা করো",
                        [{"title": "Source", "url": "https://example.com", "snippet": "Evidence"}],
                    )
        self.assertEqual(answer, "উৎসভিত্তিক উত্তর")
        self.assertEqual(post.call_args.args[0], "https://api.openai.com/v1/responses")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer test-key")
        self.assertEqual(post.call_args.kwargs["json"]["store"], False)

    def test_responses_api_failure_uses_rule_based_fallback(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.dict("sys.modules", {"agents": None}):
                with patch.object(agent_ai.requests, "post", side_effect=agent_ai.requests.Timeout):
                    answer = agent_ai.synthesize_findings(
                        "Explain a topic",
                        [{"title": "Source", "url": "https://example.com", "snippet": "Evidence"}],
                    )
        self.assertIsNone(answer)



    def test_gemini_generate_content_synthesis(self):
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "candidates": [{
                "content": {"parts": [{"text": "Gemini-উৎসভিত্তিক উত্তর"}]}
            }]
        }
        with patch.dict(os.environ, {
            "SLN_AI_PROVIDER": "gemini",
            "GEMINI_API_KEY": "gemini-test-key",
        }, clear=True):
            with patch.object(agent_ai.requests, "post", return_value=response) as post:
                answer = agent_ai.synthesize_findings(
                    "বাংলাদেশ সম্পর্কে জানাও",
                    [{"title": "Source", "url": "https://example.com", "snippet": "প্রমাণিত তথ্য"}],
                )

        self.assertEqual(answer, "Gemini-উৎসভিত্তিক উত্তর")
        self.assertEqual(
            post.call_args.args[0],
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent",
        )
        self.assertEqual(post.call_args.kwargs["headers"]["x-goog-api-key"], "gemini-test-key")
        self.assertEqual(post.call_args.kwargs["json"]["generationConfig"]["maxOutputTokens"], 1800)


if __name__ == "__main__":
    unittest.main()
