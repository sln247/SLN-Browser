import os
import threading
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import agent_hybrid
import server


def _loopback_request():
    return SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={},
    )


class FakeInteractiveBackend:
    def __init__(self):
        self.session_id = "f" * 32
        self.submit_calls = []
        self.closed = []

    def open_page(self, url):
        return {
            "session_id": self.session_id,
            "engine": "playwright_cdp",
            "url": url,
            "title": "Contact",
            "text": "Contact form",
            "links": [],
            "fields": [],
        }

    def inspect_form_submit(self, session_id, selector):
        self.assert_owned(session_id)
        return {
            "page_url": "https://example.com/contact",
            "action_url": "https://example.com/contact/send",
            "method": "POST",
            "submit_label": "Send message",
            "form_summary": "Name Message Send message",
        }

    def submit_form(self, session_id, selector, confirmed, expected_details):
        self.assert_owned(session_id)
        self.submit_calls.append((session_id, selector, confirmed, expected_details))
        return {
            "session_id": session_id,
            "engine": "playwright_cdp",
            "url": "https://example.com/contact/sent",
            "title": "Sent",
            "text": "Message sent",
            "links": [],
            "fields": [],
        }

    def assert_owned(self, session_id):
        if session_id != self.session_id:
            raise AssertionError("Unexpected browser session")

    def close_session(self, session_id):
        self.closed.append(session_id)
        return True

    def click_link(self, session_id, index):
        raise AssertionError("Unexpected link click")

    def scroll_page(self, session_id, delta_y):
        raise AssertionError("Unexpected scroll")

    def fill_field(self, session_id, selector, text):
        raise AssertionError("Unexpected field fill")


class AgentFormApprovalTests(unittest.TestCase):
    def test_form_submission_requires_explicit_user_intent(self):
        explicit_tasks = [
            "Submit this contact form",
            "form submit",
            "এই ফর্মটি জমা দাও",
            "ফর্মটি সাবমিট করো",
            "বার্তা পাঠাও",
        ]
        for task in explicit_tasks:
            with self.subTest(task=task):
                self.assertTrue(server.user_explicitly_requested_form_submission(task))

    def test_research_or_link_requests_do_not_authorize_form_submission(self):
        non_submission_tasks = [
            "Research this contact page",
            "Read the form fields and explain them",
            "Find the contact form and send me its URL",
            "এই পৃষ্ঠার যোগাযোগ ফর্ম সম্পর্কে তথ্য দাও",
            "লিংকগুলো আমাকে পাঠাও",
        ]
        for task in non_submission_tasks:
            with self.subTest(task=task):
                self.assertFalse(server.user_explicitly_requested_form_submission(task))

    def _run_with_decision(self, decision):
        run_id = ("a" if decision == "approve" else "b") * 32
        cancel_event = threading.Event()
        approval_event = threading.Event()
        backend = FakeInteractiveBackend()
        result_box = {}

        with server._AGENT_CANCEL_LOCK:
            server._AGENT_CANCEL_EVENTS[run_id] = cancel_event
            server._AGENT_APPROVAL_EVENTS[run_id] = approval_event
            server._AGENT_APPROVAL_DECISIONS[run_id] = None
            server._AGENT_REJECTED_APPROVALS.discard(run_id)

        def fake_hybrid(task, search_fn, open_fn, **kwargs):
            page = open_fn("https://example.com/contact")
            approval = kwargs["form_submit_fn"](page["session_id"], "#send")
            return {
                "planner": "Hybrid AI Planner",
                "steps": [{
                    "action": "ai_form_submit",
                    "status": "completed" if approval.get("approved") else "skipped",
                    "detail": "Approval result received",
                }],
                "findings": [{
                    "title": "Contact form",
                    "url": "https://example.com/contact",
                    "source": "Example",
                    "snippet": "Contact form processed",
                }],
                "answer": "Form action processed.",
                "agent_mode": "openai",
                "limits": {},
            }

        payload = server.AgentPlanRequest(
            task="https://example.com/contact form submit",
            browser_engine="playwright_cdp",
        )

        def worker():
            result_box["result"] = server._agent_run_execute(
                payload, run_id=run_id, cancel_event=cancel_event
            )

        thread = None
        try:
            with patch.dict(os.environ, {}, clear=True):
                with patch("server.interactive_browser_status", return_value={
                    "available": True, "reason": ""
                }):
                    with patch("server.get_browser_backend", return_value=backend):
                        with patch("server.update_run_progress"):
                            with patch.object(agent_hybrid, "hybrid_ai_enabled", return_value=True):
                                with patch.object(agent_hybrid, "run_hybrid_agent", side_effect=fake_hybrid):
                                    thread = threading.Thread(target=worker)
                                    thread.start()
                                    pending = None
                                    for _ in range(150):
                                        with server._AGENT_CANCEL_LOCK:
                                            current = server._AGENT_PENDING_ACTIONS.get(run_id)
                                            pending = dict(current) if current else None
                                        if pending:
                                            break
                                        time.sleep(0.02)
                                    self.assertIsNotNone(pending, "Agent did not publish a pending approval")
                                    self.assertEqual(pending["action_url"], "https://example.com/contact/send")
                                    self.assertEqual(pending["method"], "POST")
                                    if decision == "cancel":
                                        cancel_event.set()
                                    else:
                                        with patch("server.read_run", return_value={"status": "running"}):
                                            response = server.agent_approval(
                                                run_id,
                                                server.AgentApprovalRequest(
                                                    request_id=pending["request_id"],
                                                    decision=decision,
                                                ),
                                                _loopback_request(),
                                            )
                                        self.assertEqual(response["status"], "approved" if decision == "approve" else "rejected")
                                    thread.join(timeout=10)
                                    self.assertFalse(thread.is_alive(), "Agent did not resume after approval decision")
            result = result_box["result"]
            return result, backend
        finally:
            cancel_event.set()
            approval_event.set()
            if thread is not None and thread.is_alive():
                thread.join(timeout=3)
            with server._AGENT_CANCEL_LOCK:
                server._AGENT_CANCEL_EVENTS.pop(run_id, None)
                server._AGENT_APPROVAL_EVENTS.pop(run_id, None)
                server._AGENT_PENDING_ACTIONS.pop(run_id, None)
                server._AGENT_APPROVAL_DECISIONS.pop(run_id, None)
                server._AGENT_REJECTED_APPROVALS.discard(run_id)

    def test_form_is_submitted_only_after_explicit_approval(self):
        result, backend = self._run_with_decision("approve")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(backend.submit_calls), 1)
        session_id, selector, confirmed, expected = backend.submit_calls[0]
        self.assertEqual(session_id, backend.session_id)
        self.assertEqual(selector, "#send")
        self.assertTrue(confirmed)
        self.assertEqual(expected["action_url"], "https://example.com/contact/send")
        self.assertEqual(backend.closed, [backend.session_id])

    def test_cancelled_while_waiting_for_approval_never_submits(self):
        result, backend = self._run_with_decision("cancel")
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(backend.submit_calls, [])
        self.assertEqual(backend.closed, [backend.session_id])

    def test_rejected_form_is_never_submitted(self):
        result, backend = self._run_with_decision("reject")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(backend.submit_calls, [])
        self.assertEqual(backend.closed, [backend.session_id])


if __name__ == "__main__":
    unittest.main()
