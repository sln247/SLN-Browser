"""Tests for the read-only monitor scheduler."""
import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import monitor_store
from monitor_scheduler import run_due_monitors_once


class MonitorSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_path = monitor_store._DB_PATH
        monitor_store._DB_PATH = Path(self.temp_dir.name) / "scheduler.sqlite3"

    def tearDown(self):
        monitor_store._DB_PATH = self.old_path
        self.temp_dir.cleanup()

    def test_scheduler_persists_first_snapshot_then_detects_change(self):
        monitor = monitor_store.create_monitor("Example public updates", 15)
        first_time = datetime.now(timezone.utc) + timedelta(seconds=1)
        calls = []

        def searcher(query, limit):
            calls.append((query, limit))
            return {
                "results": [{
                    "title": "Example",
                    "url": "https://example.com",
                    "source": "Example",
                    "snippet": "Version " + str(len(calls)),
                }],
                "summary": "Current public search result",
            }

        first = asyncio.run(run_due_monitors_once(searcher, first_time))
        second_time = first_time + timedelta(minutes=16)
        second = asyncio.run(run_due_monitors_once(searcher, second_time))

        self.assertEqual(first, {"claimed": 1, "completed": 1, "changed": 0, "failed": 0})
        self.assertEqual(second, {"claimed": 1, "completed": 1, "changed": 1, "failed": 0})
        self.assertEqual(calls, [("Example public updates", 10)] * 2)
        self.assertEqual(monitor_store.read_monitor(monitor["id"])["run_count"], 2)

    def test_scheduler_records_failure_and_releases_lease(self):
        monitor = monitor_store.create_monitor("Example public updates", 15)
        now = datetime.now(timezone.utc) + timedelta(seconds=1)

        def failing_searcher(query, limit):
            raise RuntimeError("private details should not be stored")

        result = asyncio.run(run_due_monitors_once(failing_searcher, now))
        record = monitor_store.read_monitor(monitor["id"])

        self.assertEqual(result, {"claimed": 1, "completed": 0, "changed": 0, "failed": 1})
        self.assertEqual(record["last_error"], "RuntimeError")
        self.assertIsNone(record["lease_until"])


if __name__ == "__main__":
    unittest.main()
