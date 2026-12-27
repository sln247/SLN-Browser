"""Tests for durable read-only web monitor storage."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import monitor_store


class MonitorStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_path = monitor_store._DB_PATH
        monitor_store._DB_PATH = Path(self.temp_dir.name) / "monitors.sqlite3"

    def tearDown(self):
        monitor_store._DB_PATH = self.old_path
        self.temp_dir.cleanup()

    def test_create_monitor_is_due_immediately_and_is_listed(self):
        monitor = monitor_store.create_monitor("Bangladesh economy", 60)
        rows = monitor_store.list_monitors()
        self.assertEqual(rows[0]["id"], monitor["id"])
        self.assertEqual(rows[0]["status"], "active")
        self.assertEqual(rows[0]["query"], "Bangladesh economy")
        self.assertEqual(rows[0]["last_snapshot"], [])

    def test_due_monitor_is_claimed_once(self):
        monitor = monitor_store.create_monitor("AI browser agents", 15)
        now = datetime.now(timezone.utc) + timedelta(seconds=1)

        first = monitor_store.claim_due_monitors(now)
        second = monitor_store.claim_due_monitors(now)

        self.assertEqual([item["id"] for item in first], [monitor["id"]])
        self.assertEqual(second, [])
        self.assertIsNotNone(monitor_store.read_monitor(monitor["id"])["lease_until"])

    def test_change_detection_and_bounded_history(self):
        monitor = monitor_store.create_monitor("Public web updates", 15)
        start = datetime.now(timezone.utc) + timedelta(seconds=1)
        initial = [{"title": "A", "url": "https://example.com", "snippet": "Version 1"}]
        first = monitor_store.complete_monitor(monitor["id"], initial, "First check", start)
        self.assertFalse(first["changed"])

        second_time = start + timedelta(minutes=16)
        changed = [{"title": "A", "url": "https://example.com", "snippet": "Version 2"}]
        second = monitor_store.complete_monitor(
            monitor["id"], changed, "Changed", second_time
        )
        self.assertTrue(second["changed"])
        record = monitor_store.read_monitor(monitor["id"])
        self.assertEqual(record["run_count"], 2)
        self.assertEqual(len(record["history"]), 2)
        self.assertTrue(record["history"][0]["changed"])
        self.assertEqual(record["last_snapshot"][0]["snippet"], "Version 2")

    def test_pause_prevents_claim_and_resume_makes_monitor_due(self):
        monitor = monitor_store.create_monitor("Open source releases", 15)
        monitor_store.set_monitor_status(monitor["id"], "paused")
        now = datetime.now(timezone.utc) + timedelta(days=1)
        self.assertEqual(monitor_store.claim_due_monitors(now), [])

        resumed = monitor_store.set_monitor_status(monitor["id"], "active")
        self.assertEqual(resumed["status"], "active")
        self.assertEqual(
            [item["id"] for item in monitor_store.claim_due_monitors(now)],
            [monitor["id"]],
        )

    def test_active_monitor_capacity_is_bounded(self):
        for index in range(20):
            monitor_store.create_monitor("Public update " + str(index), 60)
        with self.assertRaises(ValueError):
            monitor_store.create_monitor("One too many active monitors", 60)

    def test_delete_monitor_removes_its_history(self):
        monitor = monitor_store.create_monitor("Test query", 15)
        monitor_store.complete_monitor(
            monitor["id"],
            [{"title": "A", "url": "https://example.com", "snippet": "One"}],
        )
        self.assertTrue(monitor_store.delete_monitor(monitor["id"]))
        self.assertIsNone(monitor_store.read_monitor(monitor["id"]))
        self.assertFalse(monitor_store.delete_monitor(monitor["id"]))


if __name__ == "__main__":
    unittest.main()
