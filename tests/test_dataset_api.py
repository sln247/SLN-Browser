"""API tests for the durable, localhost-only Dataset Builder."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError
from starlette.background import BackgroundTasks

import agent_store
import dataset_store
import server


def loopback_request():
    return SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={})


class DatasetApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_agent_path = agent_store._DB_PATH
        self.old_dataset_path = dataset_store._DB_PATH
        database = Path(self.temp_dir.name) / "datasets-api.sqlite3"
        agent_store._DB_PATH = database
        dataset_store._DB_PATH = database

    def tearDown(self):
        with server._AGENT_CANCEL_LOCK:
            server._AGENT_CANCEL_EVENTS.clear()
            server._AGENT_APPROVAL_EVENTS.clear()
            server._AGENT_APPROVAL_DECISIONS.clear()
            server._AGENT_REJECTED_APPROVALS.clear()
        agent_store._DB_PATH = self.old_agent_path
        dataset_store._DB_PATH = self.old_dataset_path
        self.temp_dir.cleanup()

    def test_dataset_routes_are_registered(self):
        methods = {
            (route.path, method)
            for route in server.app.routes
            for method in getattr(route, "methods", set())
        }
        self.assertIn(("/api/datasets", "POST"), methods)
        self.assertIn(("/api/datasets", "GET"), methods)
        self.assertIn(("/api/datasets/{dataset_id}", "GET"), methods)
        self.assertIn(("/api/datasets/{dataset_id}/cancel", "POST"), methods)
        self.assertIn(("/api/datasets/{dataset_id}/export.csv", "GET"), methods)
        self.assertIn(("/api/datasets/{dataset_id}", "DELETE"), methods)

    def test_create_dataset_queues_agent_job_and_is_local_only(self):
        request = loopback_request()
        payload = server.DatasetCreateRequest(
            query="Public universities in Bangladesh",
            fields=["Name", "Website", "Location"],
        )
        background = BackgroundTasks()
        with patch.object(server, "_execute_dataset_background") as worker:
            created = server.create_dataset(payload, request, background)

        job = dataset_store.read_dataset_job(created["dataset_id"])
        self.assertEqual(created["status"], "running")
        self.assertEqual(job["status"], "running")
        self.assertEqual(job["fields"], ["Name", "Website", "Location"])
        self.assertEqual(job["agent_run_id"], created["agent_run_id"])
        self.assertEqual(len(background.tasks), 1)
        self.assertIs(background.tasks[0].func, worker)

        remote = SimpleNamespace(client=SimpleNamespace(host="192.168.1.20"), headers={})
        with self.assertRaises(HTTPException) as caught:
            server.list_datasets(remote)
        self.assertEqual(caught.exception.status_code, 403)

    def test_dataset_job_capacity_returns_rate_limit(self):
        dataset_store.create_dataset_job("First dataset", ["Name"])
        dataset_store.create_dataset_job("Second dataset", ["Name"])
        with self.assertRaises(HTTPException) as caught:
            server.create_dataset(
                server.DatasetCreateRequest(query="Third public dataset", fields=["Name"]),
                loopback_request(),
                BackgroundTasks(),
            )
        self.assertEqual(caught.exception.status_code, 429)

    def test_dataset_request_rejects_empty_or_too_many_fields(self):
        with self.assertRaises(ValidationError):
            server.DatasetCreateRequest(query="Public data", fields=[])
        with self.assertRaises(ValidationError):
            server.DatasetCreateRequest(query="Public data", fields=["Field"] * 13)
        with self.assertRaises(ValidationError):
            server.DatasetCreateRequest(query="x", fields=["Name"])

    def test_cancel_prevents_delete_until_terminal_and_then_allows_export(self):
        request = loopback_request()
        background = BackgroundTasks()
        with patch.object(server, "_execute_dataset_background"):
            created = server.create_dataset(
                server.DatasetCreateRequest(query="Public organizations", fields=["Name"]),
                request,
                background,
            )
        dataset_id = created["dataset_id"]
        run_id = created["agent_run_id"]

        cancelled = server.cancel_dataset(dataset_id, request)
        self.assertEqual(cancelled["status"], "cancelling")
        self.assertTrue(server._AGENT_CANCEL_EVENTS[run_id].is_set())
        with self.assertRaises(HTTPException) as caught:
            server.delete_dataset(dataset_id, request)
        self.assertEqual(caught.exception.status_code, 409)

        server.finish_run(run_id, "cancelled", {"findings": []})
        with patch.object(server, "_execute_agent_background"):
            server._execute_dataset_background(
                dataset_id,
                run_id,
                server.AgentPlanRequest(task="Collect public organizations"),
                server._AGENT_CANCEL_EVENTS[run_id],
                "Public organizations",
                ["Name"],
            )
        job = server.get_dataset(dataset_id, request)
        self.assertEqual(job["status"], "cancelled")
        self.assertEqual(job["result"]["row_count"], 0)
        with self.assertRaises(HTTPException) as caught:
            server.export_dataset(dataset_id, request)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(server.delete_dataset(dataset_id, request), {"deleted": True})

    def test_export_and_restart_recovery_keep_source_backed_cells(self):
        run_id = agent_store.create_run("Build dataset", "local")
        agent_store.finish_run(run_id, "completed", {
            "status": "completed",
            "findings": [{
                "title": "Example",
                "url": "https://example.com",
                "source": "Example",
                "snippet": "Name: Alpha",
            }],
            "structured_comparison": [{
                "name": "Name",
                "status": "consistent",
                "values": [{
                    "source_url": "https://example.com",
                    "value": "Alpha",
                    "evidence": "Name: Alpha",
                }],
            }],
        })
        job = dataset_store.create_dataset_job("Example organizations", ["Name"])
        dataset_store.attach_agent_run(job["id"], run_id)

        self.assertEqual(server.recover_interrupted_dataset_jobs(), 1)
        record = server.get_dataset(job["id"], loopback_request())
        self.assertEqual(record["status"], "completed")
        self.assertEqual(record["result"]["rows"][0]["fields"]["Name"]["value"], "Alpha")

        exported = server.export_dataset(job["id"], loopback_request())
        self.assertIn("text/csv", exported.media_type)
        self.assertIn(b"Name: Alpha", exported.body)
        self.assertIn(b"Alpha", exported.body)


if __name__ == "__main__":
    unittest.main()
