"""Opt-in real Chromium/CDP smoke tests; skipped in the lightweight unit-test matrix."""
from __future__ import annotations

import os
import uuid
import unittest

from fastapi import HTTPException

import playwright_backend as backend


@unittest.skipUnless(
    os.getenv("SLN_BROWSER_CDP_ENDPOINT"),
    "Set SLN_BROWSER_CDP_ENDPOINT to run live Chromium/CDP smoke tests.",
)
class LiveChromiumCdpSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if backend.async_playwright is None:
            raise unittest.SkipTest("Optional Playwright package is not installed.")

    @classmethod
    def tearDownClass(cls):
        try:
            backend.run_browser_coroutine(
                backend.shutdown_interactive_browser(), timeout=30
            )
        finally:
            backend.stop_browser_loop()

    def test_real_cdp_navigation_and_session_cleanup(self):
        page = backend.run_browser_coroutine(
            backend.create_interactive_session("https://example.com"),
            timeout=60,
        )
        session_id = page["session_id"]
        try:
            self.assertEqual(page["engine"], "playwright_cdp")
            self.assertIn("example.com", page["url"])
            self.assertIn("Example Domain", page["title"])
            self.assertTrue(page["text"])
        finally:
            closed = backend.run_browser_coroutine(
                backend.close_interactive_session(session_id), timeout=20
            )
        self.assertTrue(closed)
        self.assertNotIn(session_id, backend._sessions)

    def test_real_cdp_fill_click_scroll_screenshot_and_confirmation(self):
        async def create_fixture_session():
            browser = await backend._get_browser()
            context = await browser.new_context(accept_downloads=False)
            page = await context.new_page()
            page.set_default_timeout(backend.ACTION_TIMEOUT_MS)
            await page.route("**/*", backend._guard_route)
            await page.set_content(
                """<!doctype html>
                <html><head><title>SLN Browser CDP Fixture</title>
                <style>html,body{height:3200px;min-height:3200px;overflow-y:auto}#bottom{margin-top:1800px}</style>
                </head><body>
                  <label for="query">Search</label>
                  <input id="query" type="text">
                  <input id="secret" type="password">
                  <input id="card" type="text" placeholder="Credit card number">
                  <button id="reveal" type="button"
                    onclick="document.querySelector('#result').textContent='Clicked successfully'">
                    Reveal details
                  </button>
                  <button id="danger" type="button">Delete account</button>
                  <p id="result">Waiting</p>
                  <form id="public-form" action="https://example.com/" method="GET">
                    <label for="public-name">Name</label>
                    <input id="public-name" name="name" type="text">
                    <button id="send" type="submit">Send message</button>
                  </form>
                  <form id="payment-form" action="https://example.com/" method="POST">
                    <input id="payment-field" name="card" type="text" autocomplete="cc-number" placeholder="Card number">
                    <button id="payment-submit" type="submit">Continue</button>
                  </form>
                  <p id="bottom">Bottom of fixture</p>
                </body></html>"""
            )
            session = backend.InteractiveBrowserSession(uuid.uuid4().hex, context, page)
            backend._sessions[session.id] = session
            return session.id

        session_id = backend.run_browser_coroutine(create_fixture_session(), timeout=30)
        try:
            async def read_snapshot():
                return await backend._get_session(session_id).snapshot()

            initial_snapshot = backend.run_browser_coroutine(read_snapshot(), timeout=10)
            selectors = [field["selector"] for field in initial_snapshot["fields"]]
            self.assertIn("#query", selectors)
            self.assertNotIn("#secret", selectors)
            self.assertNotIn("#card", selectors)
            with self.assertRaises(HTTPException) as password_error:
                backend.run_browser_coroutine(
                    backend.fill_interactive(session_id, "#secret", "not-allowed"),
                    timeout=20,
                )
            self.assertEqual(password_error.exception.status_code, 409)
            with self.assertRaises(HTTPException) as card_error:
                backend.run_browser_coroutine(
                    backend.fill_interactive(session_id, "#card", "test value"),
                    timeout=20,
                )
            self.assertEqual(card_error.exception.status_code, 409)

            backend.run_browser_coroutine(
                backend.fill_interactive(session_id, "#query", "SLN Browser smoke"),
                timeout=20,
            )
            async def read_input_value():
                session = backend._get_session(session_id)
                return await session.page.locator("#query").input_value()

            input_value = backend.run_browser_coroutine(
                read_input_value(), timeout=10
            )
            self.assertEqual(input_value, "SLN Browser smoke")

            clicked = backend.run_browser_coroutine(
                backend.click_interactive(session_id, selector="#reveal"),
                timeout=20,
            )
            self.assertIn("Clicked successfully", clicked["text"])

            with self.assertRaises(HTTPException) as caught:
                backend.run_browser_coroutine(
                    backend.click_interactive(session_id, selector="#danger"),
                    timeout=20,
                )
            self.assertEqual(caught.exception.status_code, 409)

            backend.run_browser_coroutine(
                backend.click_interactive(
                    session_id, selector="#danger", confirmed=True
                ),
                timeout=20,
            )

            backend.run_browser_coroutine(
                backend.scroll_interactive(session_id, 1200), timeout=20
            )
            async def read_scroll_position():
                session = backend._get_session(session_id)
                return await session.page.evaluate("window.scrollY")

            scroll_y = backend.run_browser_coroutine(
                read_scroll_position(), timeout=10
            )
            self.assertGreater(scroll_y, 0)

            screenshot = backend.run_browser_coroutine(
                backend.screenshot_interactive(session_id), timeout=20
            )
            self.assertEqual(screenshot["mime_type"], "image/png")
            self.assertTrue(screenshot["base64"].startswith("iVBOR"))

            form_details = backend.run_browser_coroutine(
                backend.inspect_form_submit(session_id, "#send"), timeout=20
            )
            self.assertEqual(form_details["method"], "GET")
            self.assertEqual(form_details["action_url"], "https://example.com/")
            with self.assertRaises(HTTPException) as submit_error:
                backend.run_browser_coroutine(
                    backend.submit_form_interactive(session_id, "#send", confirmed=False),
                    timeout=20,
                )
            self.assertEqual(submit_error.exception.status_code, 409)

            with self.assertRaises(HTTPException) as payment_error:
                backend.run_browser_coroutine(
                    backend.inspect_form_submit(session_id, "#payment-submit"),
                    timeout=20,
                )
            self.assertEqual(payment_error.exception.status_code, 403)

            changed_details = dict(form_details)
            changed_details["action_url"] = "https://example.org/"
            with self.assertRaises(HTTPException) as changed_error:
                backend.run_browser_coroutine(
                    backend.submit_form_interactive(
                        session_id, "#send", confirmed=True,
                        expected_details=changed_details,
                    ),
                    timeout=20,
                )
            self.assertEqual(changed_error.exception.status_code, 409)

            submitted = backend.run_browser_coroutine(
                backend.submit_form_interactive(
                    session_id, "#send", confirmed=True,
                    expected_details=form_details,
                ),
                timeout=60,
            )
            self.assertIn("example.com", submitted["url"])

        finally:
            closed = backend.run_browser_coroutine(
                backend.close_interactive_session(session_id), timeout=20
            )
        self.assertTrue(closed)
        self.assertNotIn(session_id, backend._sessions)


if __name__ == "__main__":
    unittest.main()
