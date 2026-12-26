"""Tests for bounded Agent source-recovery decisions."""
import unittest

from server import agent_needs_source_recovery


class AgentRecoveryTests(unittest.TestCase):
    def test_recovery_runs_when_sources_are_concentrated_on_one_host(self):
        candidates = [
            {"url": "https://example.com/a"},
            {"url": "https://www.example.com/b"},
        ]
        self.assertTrue(agent_needs_source_recovery(candidates, 5))

    def test_recovery_is_not_needed_with_four_distinct_hosts(self):
        candidates = [
            {"url": f"https://site{i}.example/article"}
            for i in range(4)
        ]
        self.assertFalse(agent_needs_source_recovery(candidates, 5))

    def test_direct_single_page_target_does_not_require_recovery(self):
        self.assertFalse(agent_needs_source_recovery(
            [{"url": "https://example.com/article"}], 1
        ))


    def test_retries_search_after_all_primary_pages_fail_to_open(self):
        from unittest.mock import patch
        from fastapi import HTTPException
        from server import AgentPlanRequest, _agent_run_execute

        primary = [
            {"title": f"Retrospective Cohort Study source {i}",
             "url": f"https://primary{i}.example/article",
             "snippet": "Retrospective cohort study design and methodology",
             "source": "Test"}
            for i in range(4)
        ]
        recovery = [
            {"title": f"Retrospective Cohort Study guide {i}",
             "url": f"https://recovery{i}.example/guide",
             "snippet": "Retrospective cohort study design and methodology",
             "source": "Recovery"}
            for i in range(3)
        ]
        search_results = [
            {"results": primary},
            {"results": recovery},
            {"results": recovery},
        ]
        def open_page(url):
            if "primary" in url:
                raise HTTPException(status_code=403, detail="HTTP 403")
            return {"title": "Retrospective Cohort Study methodology",
                    "url": url, "text": "Retrospective cohort study design methodology."}

        with patch("server.search", side_effect=search_results) as mocked_search, patch("browser_backends.get_session") as mocked_session:
            mocked_session.return_value.open.side_effect = open_page
            result = _agent_run_execute(AgentPlanRequest(task="Retrospective Cohort Study"))

        self.assertEqual(len(result["findings"]), 3, result)
        self.assertEqual(mocked_search.call_count, 3)
        self.assertTrue(any(step["action"] == "search_retry" for step in result["steps"]))

    def test_does_not_run_recovery_search_when_target_is_met(self):
        from unittest.mock import patch
        from server import AgentPlanRequest, _agent_run_execute

        primary = [
            {"title": f"Retrospective Cohort Study source {i}",
             "url": f"https://primary{i}.example/article",
             "snippet": "Retrospective cohort study design and methodology",
             "source": "Test"}
            for i in range(5)
        ]
        with patch("server.search", return_value={"results": primary}) as mocked_search, patch("browser_backends.get_session") as mocked_session:
            mocked_session.return_value.open.side_effect = lambda url: {
                "title": "Retrospective Cohort Study methodology",
                "url": url,
                "text": "Retrospective cohort study design methodology.",
            }
            result = _agent_run_execute(AgentPlanRequest(task="Retrospective Cohort Study"))

        self.assertEqual(len(result["findings"]), 5, result)
        self.assertEqual(mocked_search.call_count, 1)
        self.assertFalse(any(step["action"] == "search_retry" for step in result["steps"]))


if __name__ == "__main__":
    unittest.main()
