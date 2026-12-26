"""Route registration regression tests for the Agent API."""
import unittest
from unittest.mock import patch

import server


class AgentRouteTests(unittest.TestCase):
    def test_agent_run_has_one_registered_post_handler(self):
        routes = [
            route for route in server.app.routes
            if getattr(route, "path", None) == "/api/agent/run"
            and "POST" in getattr(route, "methods", set())
        ]
        self.assertEqual(len(routes), 1)
        self.assertEqual(routes[0].endpoint.__name__, "agent_run")

    def test_history_endpoints_are_registered(self):
        paths = {
            route.path for route in server.app.routes
            if hasattr(route, "path")
        }
        self.assertIn("/api/agent/history", paths)
        self.assertIn("/api/agent/history/{run_id}", paths)


    def test_tinyfish_live_stream_route_is_registered(self):
        routes = [
            route for route in server.app.routes
            if getattr(route, "path", None) == "/api/agent/tinyfish/stream"
            and "POST" in getattr(route, "methods", set())
        ]
        self.assertEqual(len(routes), 1)
        self.assertEqual(routes[0].endpoint.__name__, "tinyfish_agent_stream")

    def test_tinyfish_stream_returns_sse_response(self):
        payload = server.TinyFishAgentRequest(
            url="https://example.com",
            goal="Read the page",
        )
        with patch("server.prepare_tinyfish_request", return_value=("https://example.com", "server-key")):
            with patch("server.stream_tinyfish_agent", return_value=iter(["data: {}\\n\\n"])):
                response = server.tinyfish_agent_stream(payload)

        self.assertEqual(response.media_type, "text/event-stream")
        self.assertEqual(response.headers["cache-control"], "no-cache, no-transform")
        self.assertEqual(response.headers["x-accel-buffering"], "no")

if __name__ == "__main__":
    unittest.main()
