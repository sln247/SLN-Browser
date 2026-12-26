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


    def test_only_transient_browser_read_errors_are_retryable(self):
        import requests
        from fastapi import HTTPException
        from server import is_retryable_agent_read_error

        self.assertTrue(is_retryable_agent_read_error(requests.Timeout()))
        self.assertTrue(is_retryable_agent_read_error(requests.ConnectionError()))
        self.assertTrue(is_retryable_agent_read_error(HTTPException(503, "temporary")))
        self.assertTrue(is_retryable_agent_read_error(HTTPException(504, "timeout")))
        self.assertFalse(is_retryable_agent_read_error(HTTPException(429, "rate limited")))
        self.assertFalse(is_retryable_agent_read_error(HTTPException(403, "forbidden")))
        self.assertFalse(is_retryable_agent_read_error(HTTPException(404, "missing")))

    def test_retries_one_transient_direct_page_read_and_reports_it(self):
        import os
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from fastapi import HTTPException
        from server import AgentPlanRequest, _agent_run_execute

        page = {
            "session_id": "c" * 32,
            "engine": "local",
            "url": "https://example.com",
            "title": "Example Domain",
            "text": "Example Domain",
            "links": [],
        }
        session = SimpleNamespace(open=Mock(side_effect=[
            HTTPException(503, "temporary upstream failure"),
            page,
        ]))
        with patch.dict(os.environ, {}, clear=True):
            with patch("browser_backends.get_session", return_value=session):
                with patch("browser_backends.close_session", return_value=True):
                    with patch("server.time.sleep") as sleep:
                        result = _agent_run_execute(AgentPlanRequest(task="https://example.com"))
        self.assertEqual(len(result["findings"]), 1, result)
        self.assertEqual(session.open.call_count, 2)
        sleep.assert_called_once_with(0.25)
        retry_steps = [step for step in result["steps"] if step["action"] == "read_retry"]
        self.assertEqual(len(retry_steps), 1)

    def test_does_not_retry_rate_limited_browser_read(self):
        import os
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from fastapi import HTTPException
        from server import AgentPlanRequest, _agent_run_execute

        session = SimpleNamespace(open=Mock(side_effect=HTTPException(429, "rate limited")))
        with patch.dict(os.environ, {}, clear=True):
            with patch("browser_backends.get_session", return_value=session):
                with patch("browser_backends.close_session", return_value=True):
                    with patch("server.time.sleep") as sleep:
                        result = _agent_run_execute(AgentPlanRequest(task="https://example.com"))
        self.assertEqual(result["findings"], [])
        self.assertEqual(session.open.call_count, 1)
        sleep.assert_not_called()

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
