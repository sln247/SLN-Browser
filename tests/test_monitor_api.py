"""API tests for local-only durable web monitoring."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException
from pydantic import ValidationError

import monitor_store
import server


def loopback_request():
    return SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={})


class MonitorApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_path = monitor_store._DB_PATH
        monitor_store._DB_PATH = Path(self.temp_dir.name) / "api-monitors.sqlite3"

    def tearDown(self):
        monitor_store._DB_PATH = self.old_path
        self.temp_dir.cleanup()

    def test_monitor_management_routes_are_registered(self):
        methods = {
            (route.path, method)
            for route in server.app.routes
            for method in getattr(route, "methods", set())
        }
        self.assertIn(("/api/monitors", "POST"), methods)
        self.assertIn(("/api/monitors", "GET"), methods)
        self.assertIn(("/api/monitors/{monitor_id}", "GET"), methods)
        self.assertIn(("/api/monitors/{monitor_id}", "PATCH"), methods)
        self.assertIn(("/api/monitors/{monitor_id}", "DELETE"), methods)

    def test_monitor_crud_is_durable_and_local_only(self):
        request = loopback_request()
        created = server.create_web_monitor(
            server.MonitorCreateRequest(query="Bangladesh economy", interval_minutes=60),
            request,
        )
        self.assertEqual(created["status"], "active")
        self.assertEqual(created["query"], "Bangladesh economy")

        listed = server.list_web_monitors(request, limit=10)
        self.assertEqual(listed["monitors"][0]["id"], created["id"])
        fetched = server.get_web_monitor(created["id"], request)
        self.assertEqual(fetched["id"], created["id"])

        paused = server.update_web_monitor(
            created["id"], server.MonitorStatusRequest(status="paused"), request
        )
        self.assertEqual(paused["status"], "paused")
        resumed = server.update_web_monitor(
            created["id"], server.MonitorStatusRequest(status="active"), request
        )
        self.assertEqual(resumed["status"], "active")

        self.assertEqual(server.delete_web_monitor(created["id"], request), {"deleted": True})
        with self.assertRaises(HTTPException) as caught:
            server.get_web_monitor(created["id"], request)
        self.assertEqual(caught.exception.status_code, 404)

    def test_remote_client_cannot_create_or_read_monitors(self):
        remote = SimpleNamespace(
            client=SimpleNamespace(host="192.168.1.25"),
            headers={},
        )
        payload = server.MonitorCreateRequest(query="Public news", interval_minutes=60)
        with self.assertRaises(HTTPException) as caught:
            server.create_web_monitor(payload, remote)
        self.assertEqual(caught.exception.status_code, 403)
        with self.assertRaises(HTTPException) as caught:
            server.list_web_monitors(remote)
        self.assertEqual(caught.exception.status_code, 403)

    def test_monitor_interval_and_query_are_bounded(self):
        with self.assertRaises(ValidationError):
            server.MonitorCreateRequest(query="AI", interval_minutes=1)
        with self.assertRaises(ValidationError):
            server.MonitorCreateRequest(query="x", interval_minutes=60)
        with self.assertRaises(ValidationError):
            server.MonitorCreateRequest(query="a" * 301, interval_minutes=60)

    def test_startup_and_shutdown_register_monitor_scheduler_lifecycle(self):
        self.assertIn(server.start_monitor_scheduler, server.app.router.on_startup)
        self.assertIn(server.stop_monitor_scheduler, server.app.router.on_shutdown)


if __name__ == "__main__":
    unittest.main()
