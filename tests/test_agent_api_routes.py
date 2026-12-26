"""Route registration regression tests for the Agent API."""
import unittest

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

    def test_tinyfish_runtime_routes_are_not_registered(self):
        paths = {
            route.path for route in server.app.routes
            if hasattr(route, "path")
        }
        self.assertNotIn("/api/agent/tinyfish/run", paths)
        self.assertNotIn("/api/agent/tinyfish/stream", paths)


if __name__ == "__main__":
    unittest.main()
