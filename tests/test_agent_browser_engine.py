import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

import server


class AgentBrowserEngineRoutingTests(unittest.TestCase):
    def test_progress_step_list_publishes_each_new_step(self):
        snapshots = []
        steps = server._ProgressStepList(snapshots.append)
        steps.append({"action": "search", "status": "running", "detail": "Searching"})
        steps.append({"action": "search", "status": "completed", "detail": "Found sources"})
        self.assertEqual(len(steps), 2)
        self.assertEqual(len(snapshots), 2)
        self.assertEqual(snapshots[-1][-1]["status"], "completed")

    def test_cancelled_hybrid_run_keeps_findings_collected_before_cancellation(self):
        import threading
        from unittest.mock import Mock
        import agent_hybrid

        payload = server.AgentPlanRequest(task="Research example.com")
        cancel_event = threading.Event()
        finding = {
            "title": "Example",
            "url": "https://example.com",
            "source": "SLN Browser",
            "snippet": "Checkpointed evidence",
            "document_type": "html",
        }
        backend = SimpleNamespace(close_session=Mock())

        def fake_hybrid(task, search_fn, open_fn, **kwargs):
            steps = [{"action": "ai_open_page", "status": "completed", "detail": "Read example"}]
            kwargs["progress_callback"](steps)
            kwargs["checkpoint_callback"](steps, [finding])
            cancel_event.set()
            return None

        with patch("server.get_browser_backend", return_value=backend):
            with patch("server.update_run_progress") as persist:
                with patch.object(agent_hybrid, "hybrid_ai_enabled", return_value=True):
                    with patch.object(agent_hybrid, "run_hybrid_agent", side_effect=fake_hybrid):
                        result = server._agent_run_execute(
                            payload, run_id="f" * 32, cancel_event=cancel_event
                        )

        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["findings"], [finding])
        self.assertEqual(result["steps"][0]["action"], "ai_open_page")
        self.assertEqual(result["steps"][-1]["action"], "cancel")
        self.assertTrue(persist.called)

    def test_pre_cancelled_agent_returns_cancelled_without_opening_pages(self):
        import threading

        payload = server.AgentPlanRequest(task="https://example.com")
        cancel_event = threading.Event()
        cancel_event.set()
        result = server._agent_run_execute(payload, cancel_event=cancel_event)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["findings"], [])
        self.assertEqual(result["steps"][-1]["action"], "cancel")

    def test_resume_reuses_completed_findings_without_reopening_their_urls(self):
        import os
        from unittest.mock import Mock, patch

        payload = server.AgentPlanRequest(task="https://example.com")
        previous = [{
            "title": "Example Domain",
            "url": "https://example.com",
            "source": "Previous run",
            "snippet": "Previously collected evidence",
            "document_type": "html",
        }]
        with patch.dict(os.environ, {}, clear=True):
            with patch("browser_backends.get_session") as get_session:
                result = server._agent_run_execute(
                    payload, resume_findings=previous
                )
        get_session.assert_not_called()
        self.assertEqual(result["findings"], previous)
        self.assertTrue(any(
            step["action"] == "resume_checkpoint"
            for step in result["steps"]
        ))

    def test_agent_request_defaults_to_local_http(self):
        payload = server.AgentPlanRequest(task="একটি ওয়েবসাইট পড়ো")
        self.assertEqual(payload.browser_engine, "local")

    def test_agent_request_accepts_interactive_engine(self):
        payload = server.AgentPlanRequest(
            task="https://example.com খুলে পড়ো",
            browser_engine="playwright_cdp",
        )
        self.assertEqual(payload.browser_engine, "playwright_cdp")

    def test_interactive_agent_rejects_unconfigured_backend(self):
        payload = server.AgentPlanRequest(
            task="https://example.com খুলে পড়ো",
            browser_engine="playwright_cdp",
        )
        with patch("server.interactive_browser_status", return_value={
            "available": False,
            "reason": "SLN_BROWSER_CDP_ENDPOINT is not configured",
        }):
            with self.assertRaises(HTTPException) as caught:
                server._agent_run_execute(payload)
        self.assertEqual(caught.exception.status_code, 503)

    def test_rule_agent_uses_interactive_backend_and_closes_each_page(self):
        import os

        payload = server.AgentPlanRequest(
            task="https://example.com",
            browser_engine="playwright_cdp",
        )
        page = {
            "session_id": "a" * 32,
            "engine": "playwright_cdp",
            "url": "https://example.com",
            "title": "Example Domain",
            "text": "Example Domain",
            "links": [],
        }
        calls = []

        def fake_browser_call(coroutine, timeout=45):
            name = coroutine.cr_code.co_name
            coroutine.close()
            calls.append(name)
            if name == "create_interactive_session":
                return page
            if name == "close_interactive_session":
                return True
            raise AssertionError(name)

        with patch.dict(os.environ, {}, clear=True):
            with patch("server.interactive_browser_status", return_value={"available": True}):
                with patch("browser_backends.run_browser_coroutine", side_effect=fake_browser_call):
                    result = server._agent_run_execute(payload)

        self.assertEqual(result["browser_engine"], "playwright_cdp")
        self.assertEqual(len(result["findings"]), 1, result)
        self.assertEqual(calls, ["create_interactive_session", "close_interactive_session"])

    def test_local_agent_closes_its_http_session_after_reading(self):
        import os

        payload = server.AgentPlanRequest(task="https://example.com")
        page = {
            "session_id": "b" * 32,
            "engine": "local",
            "url": "https://example.com",
            "title": "Example Domain",
            "text": "Example Domain",
            "links": [],
        }
        session = SimpleNamespace(open=lambda url: page)
        with patch.dict(os.environ, {}, clear=True):
            with patch("browser_backends.get_session", return_value=session):
                with patch("browser_backends.close_session", return_value=True) as close:
                    result = server._agent_run_execute(payload)
        self.assertEqual(len(result["findings"]), 1, result)
        close.assert_called_once_with("b" * 32)

    def test_remote_agent_request_cannot_control_interactive_browser(self):
        payload = server.AgentPlanRequest(
            task="https://example.com খুলে পড়ো",
            browser_engine="playwright_cdp",
        )
        remote_request = SimpleNamespace(
            client=SimpleNamespace(host="10.0.0.8"),
            headers={},
        )
        with patch("server.create_run") as create_run:
            with self.assertRaises(HTTPException) as caught:
                server.agent_run(payload, remote_request)
        self.assertEqual(caught.exception.status_code, 403)
        create_run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
