"""Route registration regression tests for the Agent API."""
import unittest
from types import SimpleNamespace

import server


def _loopback_request():
    return SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={},
    )


class AgentRouteTests(unittest.TestCase):
    def test_local_http_form_submit_requires_confirmation_and_loopback(self):
        from fastapi import HTTPException
        from unittest.mock import Mock, patch

        payload = server.BrowserFormRequest(
            session_id="a" * 32,
            index=0,
            fields={"q": "test"},
        )
        with patch("server.get_session") as get_session:
            with self.assertRaises(HTTPException) as caught:
                server.browser_submit_form(payload, _loopback_request())
        self.assertEqual(caught.exception.status_code, 409)
        get_session.assert_not_called()

        remote_request = SimpleNamespace(
            client=SimpleNamespace(host="192.168.1.20"),
            headers={},
        )
        confirmed = server.BrowserFormRequest(
            session_id="a" * 32,
            index=0,
            fields={"q": "test"},
            confirmed=True,
        )
        with patch("server.get_session") as get_session:
            with self.assertRaises(HTTPException) as caught:
                server.browser_submit_form(confirmed, remote_request)
        self.assertEqual(caught.exception.status_code, 403)
        get_session.assert_not_called()

    def test_confirmed_local_http_form_submit_delegates_to_session(self):
        from unittest.mock import Mock, patch

        payload = server.BrowserFormRequest(
            session_id="a" * 32,
            index=2,
            fields={"q": "test"},
            confirmed=True,
        )
        session = SimpleNamespace(submit_form=Mock(return_value={"submitted": True}))
        with patch("server.get_session", return_value=session):
            result = server.browser_submit_form(payload, _loopback_request())

        self.assertEqual(result, {"submitted": True})
        session.submit_form.assert_called_once_with(2, {"q": "test"}, confirmed=True)


    def test_agent_run_has_one_registered_post_handler(self):
        routes = [
            route for route in server.app.routes
            if getattr(route, "path", None) == "/api/agent/run"
            and "POST" in getattr(route, "methods", set())
        ]
        self.assertEqual(len(routes), 1)
        self.assertEqual(routes[0].endpoint.__name__, "agent_run")

    def test_agent_start_endpoint_is_registered(self):
        routes = [
            route for route in server.app.routes
            if getattr(route, "path", None) == "/api/agent/start"
            and "POST" in getattr(route, "methods", set())
        ]
        self.assertEqual(len(routes), 1)
        self.assertEqual(routes[0].endpoint.__name__, "agent_start")

    def test_agent_start_queues_background_run_and_returns_id(self):
        import threading
        from fastapi import BackgroundTasks
        from types import SimpleNamespace
        from unittest.mock import patch

        payload = server.AgentPlanRequest(task="Find three sources about AI agents")
        request = SimpleNamespace(
            client=SimpleNamespace(host="127.0.0.1"),
            headers={},
        )
        background = BackgroundTasks()
        run_id = "a" * 32
        with patch("server.create_run", return_value=run_id) as create:
            response = server.agent_start(payload, request, background)
        create.assert_called_once_with(payload.task, payload.browser_engine)
        self.assertEqual(response, {"run_id": run_id, "status": "running"})
        self.assertEqual(len(background.tasks), 1)
        self.assertEqual(background.tasks[0].func, server._execute_agent_background)
        self.assertEqual(background.tasks[0].args[:2], (run_id, payload))
        self.assertIsInstance(background.tasks[0].args[2], threading.Event)
        with server._AGENT_CANCEL_LOCK:
            self.assertIsInstance(server._AGENT_APPROVAL_EVENTS[run_id], threading.Event)
            server._AGENT_CANCEL_EVENTS.pop(run_id, None)
            server._AGENT_APPROVAL_EVENTS.pop(run_id, None)
            server._AGENT_APPROVAL_DECISIONS.pop(run_id, None)
            server._AGENT_REJECTED_APPROVALS.discard(run_id)

    def test_background_worker_persists_terminal_result(self):
        from unittest.mock import patch

        payload = server.AgentPlanRequest(task="Read a public page")
        import threading
        result = {"status": "completed", "steps": [], "findings": []}
        cancel_event = threading.Event()
        approval_event = threading.Event()
        with server._AGENT_CANCEL_LOCK:
            server._AGENT_CANCEL_EVENTS["run-123"] = cancel_event
            server._AGENT_APPROVAL_EVENTS["run-123"] = approval_event
            server._AGENT_APPROVAL_DECISIONS["run-123"] = None
        with patch("server._agent_run_execute", return_value=result) as execute:
            with patch("server.finish_run") as finish:
                server._execute_agent_background("run-123", payload, cancel_event)
        execute.assert_called_once_with(
            payload, run_id="run-123", cancel_event=cancel_event,
            resume_findings=None,
        )
        finish.assert_called_once_with("run-123", "completed", result)
        with server._AGENT_CANCEL_LOCK:
            self.assertNotIn("run-123", server._AGENT_CANCEL_EVENTS)
            self.assertNotIn("run-123", server._AGENT_APPROVAL_EVENTS)
            self.assertNotIn("run-123", server._AGENT_APPROVAL_DECISIONS)
            self.assertNotIn("run-123", server._AGENT_REJECTED_APPROVALS)

    def test_background_worker_records_safe_failure(self):
        from fastapi import HTTPException
        from unittest.mock import patch

        import threading
        payload = server.AgentPlanRequest(task="Read a public page")
        cancel_event = threading.Event()
        with patch("server._agent_run_execute", side_effect=HTTPException(503, "unavailable")) as execute:
            with patch("server.finish_run") as finish:
                server._execute_agent_background("run-456", payload, cancel_event)
        execute.assert_called_once_with(
            payload, run_id="run-456", cancel_event=cancel_event,
            resume_findings=None,
        )
        finish.assert_called_once_with("run-456", "failed", {
            "task": payload.task.strip(),
            "browser_engine": payload.browser_engine,
            "steps": [],
            "findings": [],
            "error": "unavailable",
        })

    def test_remote_interactive_agent_start_is_rejected_before_queueing(self):
        from fastapi import BackgroundTasks, HTTPException
        from types import SimpleNamespace
        from unittest.mock import patch

        payload = server.AgentPlanRequest(
            task="https://example.com",
            browser_engine="playwright_cdp",
        )
        request = SimpleNamespace(
            client=SimpleNamespace(host="10.0.0.8"),
            headers={},
        )
        with patch("server.create_run") as create:
            with self.assertRaises(HTTPException) as caught:
                server.agent_start(payload, request, BackgroundTasks())
        self.assertEqual(caught.exception.status_code, 403)
        create.assert_not_called()

    def test_agent_resume_endpoint_is_registered(self):
        routes = [
            route for route in server.app.routes
            if getattr(route, "path", None) == "/api/agent/history/{run_id}/resume"
            and "POST" in getattr(route, "methods", set())
        ]
        self.assertEqual(len(routes), 1)
        self.assertEqual(routes[0].endpoint.__name__, "agent_resume")

    def test_agent_resume_queues_previous_findings_checkpoint(self):
        import threading
        from fastapi import BackgroundTasks
        from types import SimpleNamespace
        from unittest.mock import patch

        old_id, new_id = "1" * 32, "2" * 32
        finding = {
            "title": "Example", "url": "https://example.com",
            "source": "Test", "snippet": "Existing evidence",
        }
        previous = {
            "task": "https://example.com",
            "status": "cancelled",
            "result": {"browser_engine": "playwright_cdp", "findings": [finding]},
        }
        request = SimpleNamespace(
            client=SimpleNamespace(host="127.0.0.1"),
            headers={},
        )
        background = BackgroundTasks()
        with patch("server.read_run", return_value=previous):
            with patch("server.create_run", return_value=new_id) as create:
                response = server.agent_resume(old_id, request, background)
        self.assertEqual(response, {
            "run_id": new_id, "status": "running", "resumed_from": old_id
        })
        self.assertEqual(len(background.tasks), 1)
        self.assertEqual(background.tasks[0].func, server._execute_agent_background)
        self.assertEqual(background.tasks[0].args[0:2], (
            new_id,
            server.AgentPlanRequest(task=previous["task"], browser_engine="playwright_cdp"),
        ))
        create.assert_called_once_with(previous["task"], "playwright_cdp")
        self.assertIsInstance(background.tasks[0].args[2], threading.Event)
        self.assertEqual(background.tasks[0].args[3], [finding])
        with server._AGENT_CANCEL_LOCK:
            server._AGENT_CANCEL_EVENTS.pop(new_id, None)
            server._AGENT_APPROVAL_EVENTS.pop(new_id, None)
            server._AGENT_APPROVAL_DECISIONS.pop(new_id, None)
            server._AGENT_REJECTED_APPROVALS.discard(new_id)

    def test_agent_resume_rejects_completed_run(self):
        from fastapi import BackgroundTasks, HTTPException
        from types import SimpleNamespace
        from unittest.mock import patch

        request = SimpleNamespace(
            client=SimpleNamespace(host="127.0.0.1"),
            headers={},
        )
        with patch("server.read_run", return_value={
            "task": "Read a page", "status": "completed", "result": {}
        }):
            with self.assertRaises(HTTPException) as caught:
                server.agent_resume("3" * 32, request, BackgroundTasks())
        self.assertEqual(caught.exception.status_code, 409)

    def test_agent_approval_endpoint_is_registered(self):
        routes = [
            route for route in server.app.routes
            if getattr(route, "path", None) == "/api/agent/history/{run_id}/approval"
            and "POST" in getattr(route, "methods", set())
        ]
        self.assertEqual(len(routes), 1)
        self.assertEqual(routes[0].endpoint.__name__, "agent_approval")

    def test_agent_approval_binds_decision_to_pending_request_id(self):
        import threading
        from unittest.mock import patch

        run_id, request_id = "a" * 32, "b" * 32
        approval_event = threading.Event()
        cancel_event = threading.Event()
        with server._AGENT_CANCEL_LOCK:
            server._AGENT_APPROVAL_EVENTS[run_id] = approval_event
            server._AGENT_CANCEL_EVENTS[run_id] = cancel_event
            server._AGENT_PENDING_ACTIONS[run_id] = {"request_id": request_id}
            server._AGENT_APPROVAL_DECISIONS[run_id] = None
        try:
            with patch("server.read_run", return_value={"status": "running"}):
                response = server.agent_approval(
                    run_id,
                    server.AgentApprovalRequest(request_id=request_id, decision="approve"),
                _loopback_request(),
                )
            self.assertEqual(response["status"], "approved")
            self.assertTrue(approval_event.is_set())
            self.assertTrue(server._AGENT_APPROVAL_DECISIONS[run_id])
        finally:
            with server._AGENT_CANCEL_LOCK:
                server._AGENT_APPROVAL_EVENTS.pop(run_id, None)
                server._AGENT_CANCEL_EVENTS.pop(run_id, None)
                server._AGENT_PENDING_ACTIONS.pop(run_id, None)
                server._AGENT_APPROVAL_DECISIONS.pop(run_id, None)

    def test_agent_approval_rejects_if_run_is_cancelling(self):
        import threading
        from fastapi import HTTPException
        from unittest.mock import patch

        run_id, request_id = "f" * 32, "1" * 32
        cancel_event = threading.Event()
        cancel_event.set()
        approval_event = threading.Event()
        with server._AGENT_CANCEL_LOCK:
            server._AGENT_CANCEL_EVENTS[run_id] = cancel_event
            server._AGENT_APPROVAL_EVENTS[run_id] = approval_event
            server._AGENT_PENDING_ACTIONS[run_id] = {"request_id": request_id}
            server._AGENT_APPROVAL_DECISIONS[run_id] = None
        try:
            with patch("server.read_run", return_value={"status": "running"}):
                with self.assertRaises(HTTPException) as caught:
                    server.agent_approval(
                        run_id,
                        server.AgentApprovalRequest(request_id=request_id, decision="approve"),
                    _loopback_request(),
                    )
            self.assertEqual(caught.exception.status_code, 409)
            self.assertFalse(approval_event.is_set())
        finally:
            with server._AGENT_CANCEL_LOCK:
                server._AGENT_CANCEL_EVENTS.pop(run_id, None)
                server._AGENT_APPROVAL_EVENTS.pop(run_id, None)
                server._AGENT_PENDING_ACTIONS.pop(run_id, None)
                server._AGENT_APPROVAL_DECISIONS.pop(run_id, None)

    def test_agent_approval_reject_decision_signals_without_approving(self):
        import threading
        from unittest.mock import patch

        run_id, request_id = "2" * 32, "3" * 32
        approval_event = threading.Event()
        with server._AGENT_CANCEL_LOCK:
            server._AGENT_CANCEL_EVENTS[run_id] = threading.Event()
            server._AGENT_APPROVAL_EVENTS[run_id] = approval_event
            server._AGENT_PENDING_ACTIONS[run_id] = {"request_id": request_id}
            server._AGENT_APPROVAL_DECISIONS[run_id] = None
        try:
            with patch("server.read_run", return_value={"status": "running"}):
                response = server.agent_approval(
                    run_id,
                    server.AgentApprovalRequest(request_id=request_id, decision="reject"),
                _loopback_request(),
                )
            self.assertEqual(response["status"], "rejected")
            self.assertTrue(approval_event.is_set())
            self.assertFalse(server._AGENT_APPROVAL_DECISIONS[run_id])
        finally:
            with server._AGENT_CANCEL_LOCK:
                server._AGENT_CANCEL_EVENTS.pop(run_id, None)
                server._AGENT_APPROVAL_EVENTS.pop(run_id, None)
                server._AGENT_PENDING_ACTIONS.pop(run_id, None)
                server._AGENT_APPROVAL_DECISIONS.pop(run_id, None)

    def test_agent_approval_rejects_non_loopback_clients(self):
        import threading
        from fastapi import HTTPException
        from types import SimpleNamespace
        from unittest.mock import patch

        run_id, request_id = "9" * 32, "8" * 32
        with server._AGENT_CANCEL_LOCK:
            server._AGENT_CANCEL_EVENTS[run_id] = threading.Event()
            server._AGENT_APPROVAL_EVENTS[run_id] = threading.Event()
            server._AGENT_PENDING_ACTIONS[run_id] = {"request_id": request_id}
            server._AGENT_APPROVAL_DECISIONS[run_id] = None
        remote = SimpleNamespace(
            client=SimpleNamespace(host="10.0.0.9"),
            headers={},
        )
        try:
            with patch("server.read_run", return_value={"status": "running"}):
                with self.assertRaises(HTTPException) as caught:
                    server.agent_approval(
                        run_id,
                        server.AgentApprovalRequest(request_id=request_id, decision="approve"),
                        remote,
                    )
            self.assertEqual(caught.exception.status_code, 403)
            self.assertFalse(server._AGENT_APPROVAL_EVENTS[run_id].is_set())
        finally:
            with server._AGENT_CANCEL_LOCK:
                server._AGENT_CANCEL_EVENTS.pop(run_id, None)
                server._AGENT_APPROVAL_EVENTS.pop(run_id, None)
                server._AGENT_PENDING_ACTIONS.pop(run_id, None)
                server._AGENT_APPROVAL_DECISIONS.pop(run_id, None)

    def test_agent_approval_rejects_stale_request_id(self):
        import threading
        from fastapi import HTTPException
        from unittest.mock import patch

        run_id = "c" * 32
        approval_event = threading.Event()
        with server._AGENT_CANCEL_LOCK:
            server._AGENT_APPROVAL_EVENTS[run_id] = approval_event
            server._AGENT_CANCEL_EVENTS[run_id] = threading.Event()
            server._AGENT_PENDING_ACTIONS[run_id] = {"request_id": "d" * 32}
            server._AGENT_APPROVAL_DECISIONS[run_id] = None
        try:
            with patch("server.read_run", return_value={"status": "running"}):
                with self.assertRaises(HTTPException) as caught:
                    server.agent_approval(
                        run_id,
                        server.AgentApprovalRequest(request_id="e" * 32, decision="approve"),
                    _loopback_request(),
                    )
            self.assertEqual(caught.exception.status_code, 409)
            self.assertFalse(approval_event.is_set())
        finally:
            with server._AGENT_CANCEL_LOCK:
                server._AGENT_APPROVAL_EVENTS.pop(run_id, None)
                server._AGENT_CANCEL_EVENTS.pop(run_id, None)
                server._AGENT_PENDING_ACTIONS.pop(run_id, None)
                server._AGENT_APPROVAL_DECISIONS.pop(run_id, None)

    def test_agent_cancel_endpoint_is_registered(self):
        routes = [
            route for route in server.app.routes
            if getattr(route, "path", None) == "/api/agent/history/{run_id}/cancel"
            and "POST" in getattr(route, "methods", set())
        ]
        self.assertEqual(len(routes), 1)
        self.assertEqual(routes[0].endpoint.__name__, "agent_cancel")

    def test_agent_cancel_sets_only_the_active_run_event(self):
        import threading
        from unittest.mock import patch

        run_id = "d" * 32
        event = threading.Event()
        with server._AGENT_CANCEL_LOCK:
            server._AGENT_CANCEL_EVENTS[run_id] = event
        try:
            with patch("server.read_run", return_value={"status": "running"}):
                response = server.agent_cancel(run_id)
            self.assertEqual(response, {"run_id": run_id, "status": "cancelling"})
            self.assertTrue(event.is_set())
        finally:
            with server._AGENT_CANCEL_LOCK:
                server._AGENT_CANCEL_EVENTS.pop(run_id, None)

    def test_agent_cancel_rejects_finished_runs(self):
        from fastapi import HTTPException
        from unittest.mock import patch

        with patch("server.read_run", return_value={"status": "completed"}):
            with self.assertRaises(HTTPException) as caught:
                server.agent_cancel("e" * 32)
        self.assertEqual(caught.exception.status_code, 409)

    def test_startup_registers_interrupted_run_recovery(self):
        self.assertIn(
            server.recover_interrupted_agent_runs,
            server.app.router.on_startup,
        )

    def test_history_endpoints_are_registered(self):
        paths = {
            route.path for route in server.app.routes
            if hasattr(route, "path")
        }
        self.assertIn("/api/agent/history", paths)
        self.assertIn("/api/agent/history/{run_id}", paths)

    def test_tinyfish_runtime_routes_are_not_registered(self):
        paths = {
            route.path for route in server.app.routes
            if hasattr(route, "path")
        }
        self.assertNotIn("/api/agent/tinyfish/run", paths)
        self.assertNotIn("/api/agent/tinyfish/stream", paths)


if __name__ == "__main__":
    unittest.main()
