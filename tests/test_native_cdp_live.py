"""Opt-in live smoke tests for the lightweight direct CDP backend."""
from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from fastapi import HTTPException

import native_cdp_backend as backend
from browser_backends import get_browser_backend, PlaywrightCDPBrowserBackend


@unittest.skipUnless(
    os.getenv("SLN_BROWSER_CDP_ENDPOINT")
    and os.getenv("SLN_BROWSER_CDP_ENGINE") == "native",
    "Set a local CDP endpoint and SLN_BROWSER_CDP_ENGINE=native to run direct CDP smoke tests.",
)
class NativeCDPLiveSmokeTests(unittest.TestCase):
    @staticmethod
    def seeded_open_page(original_open_page):
        def open_page(instance, url):
            page = original_open_page(instance, url)
            session = backend._get_session(page["session_id"])
            if "example.org" in url:
                title = "Example Organization"
                fixture = "<main><h1>Example Organization</h1><p>Beta evidence from the second public site.</p></main>"
            else:
                title = "Example Domain"
                fixture = "<main><h1>Example Domain</h1><p>Example Domain is a deterministic SLN browser fixture. Alpha evidence from the first public site.</p></main>"
            backend._evaluate(
                session,
                "document.body.innerHTML=" + json.dumps(fixture)
                + "; document.title=" + json.dumps(title) + "; true",
            )
            result = backend._snapshot(session)
            result["url"] = url
            return result
        return open_page

    @classmethod
    def setUpClass(cls):
        if backend.websocket is None:
            raise unittest.SkipTest("Optional websocket-client package is not installed.")

    @classmethod
    def tearDownClass(cls):
        backend.shutdown_interactive_browser()

    def test_hybrid_ai_open_pages_reads_multiple_sites_concurrently(self):
        import server

        class FakeResponse:
            def __init__(self, payload):
                self.payload = payload

            def raise_for_status(self):
                return None

            def json(self):
                return self.payload

        first_url = "https://example.com/?source=alpha"
        second_url = "https://example.org/?source=beta"
        responses = [
            FakeResponse({
                "output": [{
                    "type": "function_call",
                    "name": "open_pages",
                    "call_id": "call-open-pages",
                    "arguments": json.dumps({"urls": [first_url, second_url]}),
                }]
            }),
            FakeResponse({
                "output": [{
                    "type": "function_call",
                    "name": "submit_comparison",
                    "call_id": "call-compare-sites",
                    "arguments": json.dumps({
                        "fields": [{
                            "name": "Evidence",
                            "values": [
                                {
                                    "source_url": first_url,
                                    "value": "Alpha",
                                    "evidence": "Alpha evidence",
                                },
                                {
                                    "source_url": second_url,
                                    "value": "Beta",
                                    "evidence": "Beta evidence",
                                },
                            ],
                        }]
                    }),
                }]
            }),
            FakeResponse({
                "output": [{
                    "type": "message",
                    "content": [{
                        "type": "output_text",
                        "text": "Two independent public sites were read and compared with quoted evidence.",
                    }],
                }]
            }),
        ]
        payload = server.AgentPlanRequest(
            task="Compare evidence from two independent public websites.",
            browser_engine="playwright_cdp",
        )
        original_open_page = PlaywrightCDPBrowserBackend.open_page
        with patch("agent_hybrid.hybrid_ai_enabled", return_value=True), patch(
            "agent_hybrid.selected_ai_provider", return_value="openai"
        ), patch("agent_hybrid.provider_api_key", return_value="test-only-key"), patch(
            "agent_hybrid.provider_model", return_value="mock-model"
        ), patch("agent_hybrid.requests.post", side_effect=responses) as provider, patch(
            "agent_ai.synthesize_findings", return_value=None
        ), patch.object(
            PlaywrightCDPBrowserBackend,
            "open_page",
            new=self.seeded_open_page(original_open_page),
        ):
            result = server._agent_run_execute(payload)

        self.assertEqual(result["agent_mode"], "hybrid_ai")
        self.assertEqual(len(result["findings"]), 2)
        self.assertEqual(provider.call_count, 3)
        self.assertTrue(result["structured_comparison"])
        found_urls = {item["url"] for item in result["findings"]}
        self.assertEqual(found_urls, {first_url, second_url})
        actions = [step["action"] for step in result["steps"]]
        self.assertGreaterEqual(actions.count("ai_open_page"), 2)
        self.assertIn("structured_comparison", actions)

    def test_hybrid_ai_tool_loop_uses_native_cdp_and_validates_evidence(self):
        import server

        class FakeResponse:
            def __init__(self, payload):
                self.payload = payload

            def raise_for_status(self):
                return None

            def json(self):
                return self.payload

        responses = [
            FakeResponse({
                "output": [{
                    "type": "function_call",
                    "name": "open_page",
                    "call_id": "call-open",
                    "arguments": json.dumps({"url": "https://example.com"}),
                }]
            }),
            FakeResponse({
                "output": [{
                    "type": "function_call",
                    "name": "submit_comparison",
                    "call_id": "call-compare",
                    "arguments": json.dumps({
                        "fields": [{
                            "name": "Page title",
                            "values": [{
                                "source_url": "https://example.com/",
                                "value": "Example Domain",
                                "evidence": "Example Domain",
                            }],
                        }]
                    }),
                }]
            }),
            FakeResponse({
                "output": [{
                    "type": "message",
                    "content": [{
                        "type": "output_text",
                        "text": "The page title is Example Domain, verified from the page text.",
                    }],
                }]
            }),
        ]
        payload = server.AgentPlanRequest(
            task="Research the page title at https://example.com and provide evidence.",
            browser_engine="playwright_cdp",
        )
        original_open_page = PlaywrightCDPBrowserBackend.open_page
        with patch("agent_hybrid.hybrid_ai_enabled", return_value=True), patch(
            "agent_hybrid.selected_ai_provider", return_value="openai"
        ), patch("agent_hybrid.provider_api_key", return_value="test-only-key"), patch(
            "agent_hybrid.provider_model", return_value="mock-model"
        ), patch("agent_hybrid.requests.post", side_effect=responses) as provider, patch(
            "agent_ai.synthesize_findings", return_value=None
        ), patch.object(
            PlaywrightCDPBrowserBackend,
            "open_page",
            new=self.seeded_open_page(original_open_page),
        ):
            result = server._agent_run_execute(payload)

        self.assertEqual(result["agent_mode"], "hybrid_ai")
        self.assertIn("Example Domain", result["answer"])
        self.assertTrue(result["findings"])
        self.assertTrue(result["structured_comparison"])
        self.assertEqual(provider.call_count, 3)
        actions = [step["action"] for step in result["steps"]]
        self.assertIn("ai_open_page", actions)
        self.assertIn("structured_comparison", actions)

    def test_rule_agent_executes_direct_url_through_native_browser_backend(self):
        import server

        payload = server.AgentPlanRequest(
            task="Read this public webpage and summarize it: https://example.com",
            browser_engine="playwright_cdp",
        )
        original_open_page = PlaywrightCDPBrowserBackend.open_page
        with patch("agent_hybrid.hybrid_ai_enabled", return_value=False), patch(
            "agent_ai.synthesize_findings", return_value=None
        ), patch.object(
            PlaywrightCDPBrowserBackend,
            "open_page",
            new=self.seeded_open_page(original_open_page),
        ):
            result = server._agent_run_execute(payload)

        self.assertEqual(result["browser_engine"], "playwright_cdp")
        self.assertTrue(result["findings"])
        self.assertIn("example.com", result["findings"][0]["url"])
        self.assertIn("Example Domain", result["findings"][0]["snippet"])
        self.assertIn(
            "completed",
            [step["status"] for step in result["steps"] if step["action"] == "extract"],
        )

    def test_native_cdp_navigation_interaction_screenshot_and_cleanup(self):
        adapter = get_browser_backend("playwright_cdp")
        page = adapter.open_page("https://example.com")
        session_id = page["session_id"]
        try:
            self.assertEqual(page["engine"], "playwright_cdp")
            self.assertIn("example.com", page["url"])
            self.assertIn("Example Domain", page["title"])

            session = backend._get_session(session_id)
            fixture = """
              <style>html,body{height:3200px;min-height:3200px;overflow-y:auto}</style>
              <label for="query">Search</label><input id="query" type="text">
              <input id="secret" type="password">
              <button id="reveal" type="button" onclick="document.querySelector('#result').textContent='Clicked successfully'">Reveal details</button>
              <button id="danger" type="button">Delete account</button>
              <p id="result">Waiting</p>
              <a id="about" href="https://example.com/">Read more</a>
              <form id="public-form" action="https://example.com/" method="GET">
                <label for="public-name">Name</label><input id="public-name" name="name" type="text">
                <button id="send" type="submit">Send message</button>
              </form>
              <form id="payment-form" action="https://example.com/" method="POST">
                <input id="payment-field" autocomplete="cc-number" type="text" placeholder="Card number">
                <button id="payment-submit" type="submit">Continue</button>
              </form>
            """
            backend._evaluate(
                session,
                "document.body.innerHTML=" + json.dumps(fixture)
                + "; document.title='SLN Native CDP Fixture';"
                + "document.documentElement.style.height='3200px';"
                + "document.body.style.height='3200px'; true",
            )
            snapshot = backend._snapshot(session)
            selectors = [field["selector"] for field in snapshot["fields"]]
            self.assertIn("#query", selectors)
            self.assertNotIn("#secret", selectors)
            self.assertNotIn("#payment-field", selectors)

            adapter.fill_field(session_id, "#query", "SLN native CDP")
            self.assertEqual(
                backend._evaluate(session, "document.querySelector('#query').value"),
                "SLN native CDP",
            )
            with self.assertRaises(HTTPException) as password_error:
                backend.fill_interactive(session_id, "#secret", "blocked", confirmed=True)
            self.assertEqual(password_error.exception.status_code, 403)

            clicked = backend.click_interactive(session_id, selector="#reveal")
            self.assertIn("Clicked successfully", clicked["text"])
            with self.assertRaises(HTTPException) as mutation_error:
                backend.click_interactive(session_id, selector="#danger")
            self.assertEqual(mutation_error.exception.status_code, 409)
            backend.click_interactive(session_id, selector="#danger", confirmed=True)

            adapter.scroll_page(session_id, 1200)
            self.assertGreater(
                backend._evaluate(session, "window.scrollY"),
                0,
            )
            screenshot = backend.screenshot_interactive(session_id)
            self.assertEqual(screenshot["mime_type"], "image/png")
            self.assertTrue(screenshot["base64"].startswith("iVBOR"))

            details = adapter.inspect_form_submit(session_id, "#send")
            self.assertEqual(details["method"], "GET")
            self.assertEqual(details["action_url"], "https://example.com/")
            with self.assertRaises(HTTPException) as payment_error:
                backend.inspect_form_submit(session_id, "#payment-submit")
            self.assertEqual(payment_error.exception.status_code, 403)
            with self.assertRaises(HTTPException) as approval_error:
                adapter.submit_form(session_id, "#send", confirmed=False, expected_details={})
            self.assertEqual(approval_error.exception.status_code, 409)
            changed_details = dict(details)
            changed_details["action_url"] = "https://example.org/"
            with self.assertRaises(HTTPException) as changed_error:
                adapter.submit_form(
                    session_id, "#send", confirmed=True, expected_details=changed_details
                )
            self.assertEqual(changed_error.exception.status_code, 409)

            followed = adapter.click_link(session_id, index=0)
            self.assertIn("example.com", followed["url"])


        finally:
            self.assertTrue(adapter.close_session(session_id))
        self.assertNotIn(session_id, backend._sessions)


if __name__ == "__main__":
    unittest.main()
