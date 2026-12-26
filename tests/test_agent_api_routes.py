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

    def test_agent_start_endpoint_is_registered(self):
        routes = [
            route for route in server.app.routes
            if getattr(route, "path", None) == "/api/agent/start"
            and "POST" in getattr(route, "methods", set())
        ]
        self.assertEqual(len(routes), 1)
        self.assertEqual(routes[0].endpoint.__name__, "agent_start")

    def test_agent_start_queues_background_run_and_returns_id(self):
        from fastapi import BackgroundTasks
        from types import SimpleNamespace
        from unittest.mock import patch

        payload = server.AgentPlanRequest(task="Find three sources about AI agents")
        request = SimpleNamespace(
            client=SimpleNamespace(host="127.0.0.1"),
            headers={},
        )
        background = BackgroundTasks()
        with patch("server.create_run", return_value="a" * 32) as create:
            response = server.agent_start(payload, request, background)
        create.assert_called_once_with(payload.task)
        self.assertEqual(response, {"run_id": "a" * 32, "status": "running"})
        self.assertEqual(len(background.tasks), 1)
        self.assertEqual(background.tasks[0].func, server._execute_agent_background)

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
