"""Regression tests for Agent candidate URL selection."""
import unittest

from server import select_agent_candidates


class AgentCandidateSelectionTests(unittest.TestCase):
    def test_selects_valid_english_sources_from_search_results(self):
        candidates = [
            {"title": "Simply Psychology", "url": "https://www.simplypsychology.org/retrospective-cohort-study.html"},
            {"title": "Wikipedia", "url": "https://en.wikipedia.org/wiki/Retrospective_cohort_study"},
            {"title": "ResearchCrave", "url": "https://researchcrave.com/blog/cohort-study"},
            {"title": "Scribbr", "url": "https://www.scribbr.com/methodology/retrospective-cohort-study/"},
            {"title": "PMC", "url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC9536647/"},
            {"title": "Bangla Wikipedia", "url": "https://bn.wikipedia.org/wiki/example"},
        ]
        selected, stats = select_agent_candidates(candidates, "retrospective cohort study", 5)
        self.assertEqual(len(selected), 5)
        self.assertEqual(stats["bangla_wikipedia"], 1)
        self.assertEqual(stats["invalid"], 0)

    def test_prefers_independent_publishers_before_wikipedia(self):
        candidates = [
            {"title": "Wikipedia", "url": "https://en.wikipedia.org/wiki/Bangladesh"},
            {"title": "World Bank", "url": "https://www.worldbank.org/en/country/bangladesh"},
            {"title": "Bangladesh Bank", "url": "https://www.bb.org.bd/econdata"},
        ]
        selected, _ = select_agent_candidates(candidates, "bangladesh economy", 1)
        self.assertEqual(
            [item["url"] for item in selected[:2]],
            [
                "https://www.worldbank.org/en/country/bangladesh",
                "https://www.bb.org.bd/econdata",
            ],
        )

    def test_reports_invalid_duplicate_and_domain_limit_rejections(self):
        candidates = [
            {"url": "javascript:alert(1)"},
            {"url": "https://example.com/a"},
            {"url": "https://example.com/a#fragment"},
            {"url": "https://example.com/b"},
            {"url": "https://example.com/c"},
        ]
        selected, stats = select_agent_candidates(candidates, "cohort study", 5)
        self.assertEqual(len(selected), 2)
        self.assertEqual(stats["invalid"], 1)
        self.assertEqual(stats["duplicate"], 1)
        self.assertEqual(stats["domain_limit"], 1)

    def test_empty_candidate_list_is_reported_without_exception(self):
        selected, stats = select_agent_candidates([], "cohort study", 5)
        self.assertEqual(selected, [])
        self.assertEqual(stats["budget"], 10)


if __name__ == "__main__":
    unittest.main()
