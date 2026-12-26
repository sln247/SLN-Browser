import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

import server


class AgentBrowserEngineRoutingTests(unittest.TestCase):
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
