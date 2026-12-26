"""Deterministic unit tests for SLN Agent relevance helpers.

Run with: python -m unittest discover -s tests -v
"""
import unittest

from server import agent_page_is_relevant, agent_search_query, normalize_url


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

    def test_url_normalization_removes_tracking_query_and_www(self):
        self.assertEqual(
            normalize_url("https://www.example.com/path/?utm_source=test"),
            "https://example.com/path",
        )


if __name__ == "__main__":
    unittest.main()
