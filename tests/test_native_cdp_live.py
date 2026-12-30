"""Opt-in live smoke tests for the lightweight direct CDP backend."""
from __future__ import annotations

import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from fastapi import HTTPException

import native_cdp_backend as backend


@unittest.skipUnless(
    os.getenv("SLN_BROWSER_CDP_ENDPOINT")
    and os.getenv("SLN_BROWSER_CDP_ENGINE") == "native",
    "Set a local CDP endpoint and SLN_BROWSER_CDP_ENGINE=native to run direct CDP smoke tests.",
)
class NativeCDPLiveSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if backend.websocket is None:
            raise unittest.SkipTest("Optional websocket-client package is not installed.")

    @classmethod
    def tearDownClass(cls):
        backend.shutdown_interactive_browser()

    def test_native_cdp_navigation_interaction_screenshot_and_cleanup(self):
        page = backend.create_interactive_session("https://example.com")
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

            backend.fill_interactive(session_id, "#query", "SLN native CDP")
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

            backend.scroll_interactive(session_id, 1200)
            self.assertGreater(
                backend._evaluate(session, "window.scrollY"),
                0,
            )
            screenshot = backend.screenshot_interactive(session_id)
            self.assertEqual(screenshot["mime_type"], "image/png")
            self.assertTrue(screenshot["base64"].startswith("iVBOR"))

            details = backend.inspect_form_submit(session_id, "#send")
            self.assertEqual(details["method"], "GET")
            self.assertEqual(details["action_url"], "https://example.com/")
            with self.assertRaises(HTTPException) as payment_error:
                backend.inspect_form_submit(session_id, "#payment-submit")
            self.assertEqual(payment_error.exception.status_code, 403)
            with self.assertRaises(HTTPException) as approval_error:
                backend.submit_form_interactive(session_id, "#send", confirmed=False)
            self.assertEqual(approval_error.exception.status_code, 409)

            class LocalHandler(BaseHTTPRequestHandler):
                hits = 0

                def do_GET(self):
                    type(self).hits += 1
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"private target reached")

                def log_message(self, format, *args):
                    return

            local_server = HTTPServer(("127.0.0.1", 0), LocalHandler)
            local_thread = threading.Thread(target=local_server.serve_forever, daemon=True)
            local_thread.start()
            try:
                port = local_server.server_address[1]
                fetch_result = backend._evaluate(
                    session,
                    "fetch('http://127.0.0.1:" + str(port) + "/secret')"
                    ".then(()=>false).catch(()=>true)",
                    timeout=10,
                )
                self.assertTrue(fetch_result)
                self.assertEqual(LocalHandler.hits, 0)
            finally:
                local_server.shutdown()
                local_server.server_close()
                local_thread.join(timeout=2)
        finally:
            self.assertTrue(backend.close_interactive_session(session_id))
        self.assertNotIn(session_id, backend._sessions)


if __name__ == "__main__":
    unittest.main()
