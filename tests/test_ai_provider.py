"""Tests for server-side AI provider selection."""
import os
import unittest
from unittest.mock import patch

from ai_provider import provider_api_key, provider_model, selected_ai_provider


class AIProviderSelectionTests(unittest.TestCase):
    def test_auto_prefers_openai_for_backward_compatibility(self):
        with patch.dict(os.environ, {
            "OPENAI_API_KEY": "openai-key",
            "GEMINI_API_KEY": "gemini-key",
        }, clear=True):
            self.assertEqual(selected_ai_provider(), "openai")

    def test_auto_uses_gemini_when_openai_key_is_absent(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "gemini-key"}, clear=True):
            self.assertEqual(selected_ai_provider(), "gemini")

    def test_explicit_gemini_selection_overrides_openai_key(self):
        with patch.dict(os.environ, {
            "SLN_AI_PROVIDER": "gemini",
            "OPENAI_API_KEY": "openai-key",
            "GEMINI_API_KEY": "gemini-key",
            "GEMINI_MODEL": "gemini-test-model",
        }, clear=True):
            self.assertEqual(selected_ai_provider(), "gemini")
            self.assertEqual(provider_api_key("gemini"), "gemini-key")
            self.assertEqual(provider_model("gemini"), "gemini-test-model")

    def test_explicit_provider_without_its_key_disables_ai(self):
        with patch.dict(os.environ, {
            "SLN_AI_PROVIDER": "gemini",
            "OPENAI_API_KEY": "openai-key",
        }, clear=True):
            self.assertIsNone(selected_ai_provider())

    def test_unknown_provider_does_not_silently_select_one(self):
        with patch.dict(os.environ, {
            "SLN_AI_PROVIDER": "unknown",
            "OPENAI_API_KEY": "openai-key",
            "GEMINI_API_KEY": "gemini-key",
        }, clear=True):
            self.assertIsNone(selected_ai_provider())


if __name__ == "__main__":
    unittest.main()
