"""Tests for source-backed Dataset Builder transformation and CSV export."""
import unittest

from dataset_builder import (
    build_dataset_result,
    build_dataset_task,
    dataset_to_csv,
    normalize_dataset_fields,
)


class DatasetBuilderTests(unittest.TestCase):
    def test_normalizes_fields_and_rejects_duplicates_or_unbounded_schemas(self):
        self.assertEqual(
            normalize_dataset_fields(["  Name  ", "Website", "Location"]),
            ["Name", "Website", "Location"],
        )
        with self.assertRaisesRegex(ValueError, "একই field"):
            normalize_dataset_fields(["Name", " name "])
        with self.assertRaises(ValueError):
            normalize_dataset_fields(["Field"] * 13)
        with self.assertRaises(ValueError):
            normalize_dataset_fields(["X" * 81])
        with self.assertRaises(ValueError):
            normalize_dataset_fields(["A" * 80] * 4)

    def test_dataset_task_is_bounded_and_explicitly_requires_evidence(self):
        task = build_dataset_task("বাংলাদেশের বিশ্ববিদ্যালয়", ["নাম", "ওয়েবসাইট", "অবস্থান"])
        self.assertLessEqual(len(task), 1000)
        self.assertIn("submit_comparison", task)
        self.assertIn("Never guess", task)
        with self.assertRaises(ValueError):
            build_dataset_task("x" * 251, ["Name"])

    def test_builds_rows_only_from_findings_and_validated_comparison(self):
        agent_result = {
            "answer": "দুটি উৎস থেকে তথ্য সংগ্রহ হয়েছে।",
            "agent_mode": "hybrid_ai",
            "findings": [
                {"title": "University A", "url": "https://example.com/a", "source": "Example"},
                {"title": "University B", "url": "https://example.com/b", "source": "Example"},
            ],
            "structured_comparison": [
                {
                    "name": "Name",
                    "status": "consistent",
                    "values": [
                        {
                            "source_url": "https://example.com/a",
                            "value": "University A",
                            "evidence": "Name: University A",
                        },
                        {
                            "source_url": "https://example.com/b",
                            "value": "University B",
                            "evidence": "Name: University B",
                        },
                        {
                            "source_url": "https://not-opened.example",
                            "value": "Invented",
                            "evidence": "Name: Invented",
                        },
                    ],
                },
                {
                    "name": "Website",
                    "status": "not_found",
                    "values": [],
                },
            ],
        }

        dataset = build_dataset_result(agent_result, ["Name", "Website"], "Universities")

        self.assertEqual(dataset["status"], "partial")
        self.assertEqual(dataset["query"], "Universities")
        self.assertEqual(dataset["row_count"], 2)
        self.assertEqual(dataset["rows"][0]["fields"]["Name"]["value"], "University A")
        self.assertEqual(dataset["rows"][0]["fields"]["Name"]["evidence"], "Name: University A")
        self.assertEqual(dataset["rows"][0]["fields"]["Website"]["value"], "")
        self.assertEqual(dataset["rows"][1]["fields"]["Name"]["value"], "University B")

    def test_no_findings_produces_failed_dataset_without_fabricated_rows(self):
        dataset = build_dataset_result(
            {"findings": [], "structured_comparison": []},
            ["Name"],
            "Public organizations",
        )
        self.assertEqual(dataset["status"], "failed")
        self.assertEqual(dataset["rows"], [])
        self.assertEqual(dataset["row_count"], 0)

    def test_csv_sanitizes_user_controlled_field_headers(self):
        dataset = build_dataset_result(
            {"findings": [], "structured_comparison": []},
            ["=SUM(A1:A2)"],
            "Test",
        )
        csv_text = dataset_to_csv(dataset)
        self.assertIn("'=SUM(A1:A2)", csv_text)

    def test_csv_neutralizes_spreadsheet_formula_injection(self):
        dataset = build_dataset_result(
            {
                "findings": [{
                    "title": "=HYPERLINK(1)",
                    "url": "https://example.com",
                    "source": "Example",
                }],
                "structured_comparison": [{
                    "name": "Name",
                    "values": [{
                        "source_url": "https://example.com",
                        "value": "=CMD()",
                        "evidence": "=CMD()",
                    }],
                }],
            },
            ["Name"],
            "Test",
        )
        csv_text = dataset_to_csv(dataset)
        self.assertIn("'=HYPERLINK(1)", csv_text)
        self.assertIn("'=CMD()", csv_text)

    def test_csv_contains_source_and_evidence_columns_with_quoted_values(self):
        dataset = build_dataset_result(
            {
                "findings": [{
                    "title": 'A "quoted" source',
                    "url": "https://example.com",
                    "source": "Example",
                }],
                "structured_comparison": [{
                    "name": "Name",
                    "values": [{
                        "source_url": "https://example.com",
                        "value": "Alpha, Inc.",
                        "evidence": 'Name: "Alpha, Inc."',
                    }],
                }],
            },
            ["Name"],
            "Organizations",
        )
        csv_text = dataset_to_csv(dataset)
        self.assertTrue(csv_text.startswith("\ufeff"))
        self.assertIn('"Source title","Source URL","Source","Name","Name evidence"', csv_text)
        self.assertIn('"Alpha, Inc."', csv_text)
        self.assertIn('"Name: ""Alpha, Inc."""', csv_text)


if __name__ == "__main__":
    unittest.main()
