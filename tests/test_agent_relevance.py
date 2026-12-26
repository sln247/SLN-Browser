"""Deterministic unit tests for SLN Agent relevance helpers.

Run with: python -m unittest discover -s tests -v
"""
import unittest

from server import agent_page_is_relevant, agent_run_status, agent_search_query, agent_target_page_count, normalize_url


class AgentRelevanceTests(unittest.TestCase):
    def test_question_is_reduced_to_topic_terms(self):
        self.assertEqual(
            agent_search_query("What is a Retrospective Cohort Study?"),
            "retrospective cohort study",
        )

    def test_matching_title_is_relevant(self):
        self.assertTrue(agent_page_is_relevant(
            "retrospective cohort study",
            "What Is a Retrospective Cohort Study? | Definition & Examples",
            "A retrospective cohort study is an observational study design.",
        ))

    def test_unrelated_page_is_not_relevant(self):
        self.assertFalse(agent_page_is_relevant(
            "retrospective cohort study",
            "Yusufpur Union, Debidwar",
            "A local union in Bangladesh with administrative information.",
        ))

    def test_adaptive_page_budget_defaults_to_five(self):
        self.assertEqual(agent_target_page_count("What is a cohort study?"), 5)

    def test_research_task_gets_eight_pages(self):
        self.assertEqual(agent_target_page_count("Do detailed research on cohort studies"), 8)

    def test_explicit_page_count_is_capped_at_twelve(self):
        self.assertEqual(agent_target_page_count("Read 20 pages about this"), 12)

    def test_bangla_digit_count_is_supported(self):
        self.assertEqual(agent_target_page_count("সর্বোচ্চ ৭টি উৎস পড়ো"), 7)

    def test_direct_url_reads_one_page(self):
        self.assertEqual(agent_target_page_count("https://example.com", True), 1)

    def test_target_count_controls_completion(self):
        self.assertEqual(agent_run_status(5, 2, 5), "completed")

    def test_partial_when_some_findings_but_fewer_than_three_and_errors(self):
        self.assertEqual(agent_run_status(1, 2, 5), "partial")

    def test_failed_when_no_findings(self):
        self.assertEqual(agent_run_status(0, 2, 5), "failed")

    def test_url_normalization_removes_tracking_query_and_www(self):
        self.assertEqual(
            normalize_url("https://www.example.com/path/?utm_source=test"),
            "https://example.com/path",
        )


if __name__ == "__main__":
    unittest.main()
