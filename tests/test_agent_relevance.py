"""Deterministic unit tests for SLN Agent relevance helpers.

Run with: python -m unittest discover -s tests -v
"""
import unittest

from server import agent_page_is_relevant, agent_relevance_score, agent_run_status, agent_search_query, agent_search_result_is_relevant, agent_target_page_count, normalize_url


class AgentRelevanceTests(unittest.TestCase):
    def test_question_is_reduced_to_topic_terms(self):
        self.assertEqual(
            agent_search_query("What is a Retrospective Cohort Study?"),
            "retrospective cohort study",
        )


    def test_bangla_task_keeps_complete_words_and_removes_instructions(self):
        task = (
            "বাংলাদেশের বর্তমান অর্থনৈতিক অবস্থা নিয়ে ৩টি নির্ভরযোগ্য ওয়েবসাইটে অনুসন্ধান করো। "
            "প্রতিটি সাইটের তথ্য পড়ো, গুরুত্বপূর্ণ তথ্য তুলনা করো এবং সূত্রসহ ফলাফল দাও।"
        )
        self.assertEqual(agent_search_query(task), "বাংলাদেশ অর্থনৈতিক অবস্থা")

    def test_english_research_instructions_reduce_to_topic(self):
        self.assertEqual(
            agent_search_query(
                "Research Bangladesh economy using 3 reliable sources, extract facts and compare."
            ),
            "bangladesh economy",
        )

    def test_bangla_economy_query_matches_english_search_results(self):
        self.assertTrue(agent_search_result_is_relevant(
            "বাংলাদেশ অর্থনৈতিক অবস্থা",
            "Bangladesh economy outlook and growth",
            "The latest economic outlook discusses inflation and GDP growth.",
        ))

    def test_bangla_economy_query_rejects_incidental_bangladesh_mention(self):
        self.assertFalse(agent_search_result_is_relevant(
            "বাংলাদেশ অর্থনৈতিক অবস্থা",
            "Bangladesh travel guide",
            "A guide to places to visit, hotels and transport.",
        ))

    def test_bangla_query_tokens_are_not_split_by_vowel_marks(self):
        from server import query_terms
        self.assertEqual(query_terms("বাংলাদেশের অর্থনৈতিক পরিস্থিতি"), [
            "বাংলাদেশের", "অর্থনৈতিক", "পরিস্থিতি"
        ])

    def test_relevance_filter_is_stable_for_identical_input(self):
        query = "retrospective cohort study"
        title = "Retrospective Cohort Study: Definition and Design"
        snippet = "A retrospective cohort study follows a defined group."
        first = agent_search_result_is_relevant(query, title, snippet)
        second = agent_search_result_is_relevant(query, title, snippet)
        self.assertEqual(first, second)
        self.assertEqual(
            agent_relevance_score(query, title, snippet),
            agent_relevance_score(query, title, snippet),
        )

    def test_question_word_noise_does_not_change_topic_score(self):
        title = "Retrospective Cohort Study: Definition and Design"
        snippet = "A retrospective cohort study follows a defined group."
        self.assertEqual(
            agent_relevance_score("retrospective cohort study", title, snippet),
            agent_relevance_score("what is a retrospective cohort study", title, snippet),
        )

    def test_incidental_single_topic_word_is_rejected(self):
        self.assertFalse(agent_search_result_is_relevant(
            "retrospective cohort study",
            "General research methods",
            "This article briefly mentions retrospective studies.",
        ))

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

    def test_partial_when_findings_below_target_without_errors(self):
        self.assertEqual(agent_run_status(2, 0, 5), "partial")

    def test_failed_when_no_findings(self):
        self.assertEqual(agent_run_status(0, 2, 5), "failed")

    def test_url_normalization_removes_tracking_query_and_www(self):
        self.assertEqual(
            normalize_url("https://www.example.com/path/?utm_source=test"),
            "https://example.com/path",
        )


if __name__ == "__main__":
    unittest.main()
