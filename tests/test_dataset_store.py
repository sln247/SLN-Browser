"""Tests for durable Dataset Builder job storage."""
import tempfile
import unittest
from pathlib import Path

import dataset_store


class DatasetStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_path = dataset_store._DB_PATH
        dataset_store._DB_PATH = Path(self.temp_dir.name) / "datasets.sqlite3"

    def tearDown(self):
        dataset_store._DB_PATH = self.old_path
        self.temp_dir.cleanup()

    def test_job_creation_attachment_and_result_persistence(self):
        job = dataset_store.create_dataset_job("Public universities", ["Name", "Website"])
        self.assertEqual(job["status"], "queued")
        self.assertTrue(dataset_store.attach_agent_run(job["id"], "a" * 32))
        self.assertFalse(dataset_store.attach_agent_run(job["id"], "b" * 32))
        result = {
            "status": "completed",
            "fields": ["Name", "Website"],
            "rows": [{
                "source_title": "University",
                "source_url": "https://example.com",
                "fields": {"Name": {"value": "Example", "evidence": "Name: Example"}},
            }],
            "row_count": 1,
        }
        self.assertTrue(dataset_store.finish_dataset_job(job["id"], "completed", result))
        record = dataset_store.read_dataset_job(job["id"])
        self.assertEqual(record["status"], "completed")
        self.assertEqual(record["agent_run_id"], "a" * 32)
        self.assertEqual(record["row_count"], 1)
        self.assertEqual(record["result"]["rows"][0]["fields"]["Name"]["value"], "Example")
        self.assertEqual(dataset_store.list_dataset_jobs()[0]["id"], job["id"])

    def test_running_jobs_cannot_be_deleted_but_terminal_jobs_can(self):
        job = dataset_store.create_dataset_job("Public data", ["Name"])
        dataset_store.attach_agent_run(job["id"], "c" * 32)
        self.assertFalse(dataset_store.delete_dataset_job(job["id"]))
        dataset_store.finish_dataset_job(
            job["id"], "cancelled", {"status": "cancelled", "fields": ["Name"], "rows": []}
        )
        self.assertTrue(dataset_store.delete_dataset_job(job["id"]))
        self.assertIsNone(dataset_store.read_dataset_job(job["id"]))

    def test_active_dataset_job_capacity_is_bounded(self):
        dataset_store.create_dataset_job("First dataset", ["Name"])
        dataset_store.create_dataset_job("Second dataset", ["Name"])
        with self.assertRaises(ValueError):
            dataset_store.create_dataset_job("Third dataset", ["Name"])

    def test_active_jobs_are_available_for_restart_reconciliation(self):
        queued = dataset_store.create_dataset_job("One query", ["Name"])
        running = dataset_store.create_dataset_job("Second query", ["Name"])
        dataset_store.attach_agent_run(running["id"], "d" * 32)
        active = dataset_store.list_active_dataset_jobs()
        self.assertEqual({item["id"] for item in active}, {queued["id"], running["id"]})


if __name__ == "__main__":
    unittest.main()
