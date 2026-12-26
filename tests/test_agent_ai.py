"""Tests for optional OpenAI Agents SDK integration."""
import os
import unittest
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


if __name__ == "__main__":
    unittest.main()
