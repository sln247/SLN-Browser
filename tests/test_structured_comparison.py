"""Tests for evidence-validated structured extraction and comparison."""
import unittest

from structured_comparison import build_structured_comparison


class StructuredComparisonTests(unittest.TestCase):
    def setUp(self):
        self.evidence = {
            "https://example.com/a": "Product price is 120 taka. Brand is Alpha.",
            "https://example.org/b": "The listed price is 150 taka. Brand is Alpha.",
        }

    def test_consistent_values_keep_source_and_quote(self):
        result = build_structured_comparison({"fields": [{
            "name": "Brand",
            "values": [
                {"source_url": "https://example.com/a", "value": "Alpha", "evidence": "Brand is Alpha."},
                {"source_url": "https://example.org/b", "value": "Alpha", "evidence": "Brand is Alpha."},
            ],
        }]}, self.evidence)
        self.assertEqual(result[0]["status"], "consistent")
        self.assertEqual(result[0]["values"][0]["source_url"], "https://example.com/a")

    def test_conflicting_values_are_not_collapsed(self):
        result = build_structured_comparison({"fields": [{
            "name": "Price",
            "values": [
                {"source_url": "https://example.com/a", "value": "120 taka", "evidence": "Product price is 120 taka."},
                {"source_url": "https://example.org/b", "value": "150 taka", "evidence": "The listed price is 150 taka."},
            ],
        }]}, self.evidence)
        self.assertEqual(result[0]["status"], "conflict")
        self.assertEqual([x["value"] for x in result[0]["values"]], ["120 taka", "150 taka"])

    def test_missing_field_is_reported(self):
        result = build_structured_comparison({"fields": [{"name": "Warranty", "values": []}]}, self.evidence)
        self.assertEqual(result[0]["status"], "not_found")
        self.assertEqual(result[0]["values"], [])

    def test_rejects_unopened_source(self):
        with self.assertRaisesRegex(ValueError, "not opened"):
            build_structured_comparison({"fields": [{"name": "Price", "values": [{
                "source_url": "https://unknown.example", "value": "120 taka", "evidence": "Price is 120 taka.",
            }]}]}, self.evidence)

    def test_rejects_quote_not_present_in_page(self):
        with self.assertRaisesRegex(ValueError, "does not match"):
            build_structured_comparison({"fields": [{"name": "Price", "values": [{
                "source_url": "https://example.com/a", "value": "999 taka", "evidence": "Price is 999 taka.",
            }]}]}, self.evidence)

    def test_rejects_value_not_in_quote(self):
        with self.assertRaisesRegex(ValueError, "not present"):
            build_structured_comparison({"fields": [{"name": "Price", "values": [{
                "source_url": "https://example.com/a", "value": "999 taka",
                "evidence": "Product price is 120 taka.",
            }]}]}, self.evidence)

    def test_rejects_quote_that_matches_only_inside_a_larger_number(self):
        evidence = {"https://example.com/a": "Product price is 1200 taka."}
        with self.assertRaisesRegex(ValueError, "does not match"):
            build_structured_comparison({"fields": [{
                "name": "Price",
                "values": [{
                    "source_url": "https://example.com/a",
                    "value": "120",
                    "evidence": "Product price is 120",
                }],
            }]}, evidence)

    def test_rejects_value_that_matches_only_inside_a_larger_number(self):
        with self.assertRaisesRegex(ValueError, "not present"):
            build_structured_comparison({"fields": [{
                "name": "Price",
                "values": [{
                    "source_url": "https://example.com/a",
                    "value": "20 taka",
                    "evidence": "Product price is 120 taka.",
                }],
            }]}, self.evidence)

    def test_rejects_word_prefix_inside_a_longer_unicode_token(self):
        evidence = {"https://example.com/a": "ব্র্যান্ডটি AlphaPro"}
        with self.assertRaisesRegex(ValueError, "not present"):
            build_structured_comparison({"fields": [{
                "name": "Brand",
                "values": [{
                    "source_url": "https://example.com/a",
                    "value": "Alpha",
                    "evidence": "ব্র্যান্ডটি AlphaPro",
                }],
            }]}, evidence)

    def test_accepts_exact_bengali_value_with_punctuation(self):
        evidence = {"https://example.com/a": "পণ্যের দাম ১২০ টাকা।"}
        result = build_structured_comparison({"fields": [{
            "name": "দাম",
            "values": [{
                "source_url": "https://example.com/a",
                "value": "১২০ টাকা",
                "evidence": "পণ্যের দাম ১২০ টাকা।",
            }],
        }]}, evidence)
        self.assertEqual(result[0]["status"], "consistent")
        self.assertEqual(result[0]["values"][0]["value"], "১২০ টাকা")

    def test_enforces_field_and_source_limits(self):
        with self.assertRaisesRegex(ValueError, "1 and 12"):
            build_structured_comparison({"fields": []}, self.evidence)
        with self.assertRaisesRegex(ValueError, "at most four"):
            build_structured_comparison({"fields": [{"name": "Price", "values": [{}] * 5}]}, self.evidence)

    def test_hybrid_agent_returns_only_evidence_validated_comparison(self):
        import os
        from unittest.mock import Mock, patch
        import agent_hybrid

        session_id = "b" * 32
        open_call = {
            "type": "function_call", "name": "open_page", "call_id": "open-1",
            "arguments": '{"url":"https://example.com/product"}',
        }
        compare_call = {
            "type": "function_call", "name": "submit_comparison", "call_id": "compare-1",
            "arguments": {
                "fields": [{
                    "name": "Price",
                    "values": [{
                        "source_url": "https://example.com/product",
                        "value": "120 taka",
                        "evidence": "Price: 120 taka",
                    }],
                }],
            },
        }
        final = {"type": "message", "content": [{"type": "output_text", "text": "দাম যাচাই করা হয়েছে।"}]}
        def response(items):
            mocked = Mock()
            mocked.raise_for_status.return_value = None
            mocked.json.return_value = {"output": items}
            return mocked
        page = {
            "url": "https://example.com/product", "title": "Product",
            "text": "Product details. Price: 120 taka", "links": [], "session_id": session_id,
        }
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=[
                response([open_call]), response([compare_call]), response([final]),
            ]):
                result = agent_hybrid.run_hybrid_agent(
                    "এই পণ্যের দাম বের করো", lambda query, limit: [], lambda url: page,
                )
        self.assertEqual(result["structured_comparison"][0]["status"], "consistent")
        self.assertEqual(result["structured_comparison"][0]["values"][0]["value"], "120 taka")



if __name__ == "__main__":
    unittest.main()
