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

    def test_enforces_field_and_source_limits(self):
        with self.assertRaisesRegex(ValueError, "1 and 12"):
            build_structured_comparison({"fields": []}, self.evidence)
        with self.assertRaisesRegex(ValueError, "at most four"):
            build_structured_comparison({"fields": [{"name": "Price", "values": [{}] * 5}]}, self.evidence)


if __name__ == "__main__":
    unittest.main()
