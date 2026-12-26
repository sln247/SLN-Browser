"""Tests for the persistent Agent run store."""
import os
import tempfile
import unittest
from pathlib import Path

import agent_store


class AgentStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_path = agent_store._DB_PATH
        agent_store._DB_PATH = Path(self.temp_dir.name) / "test.sqlite3"

    def tearDown(self):
        agent_store._DB_PATH = self.old_path
        self.temp_dir.cleanup()

    def test_run_is_created_and_listed(self):
        run_id = agent_store.create_run("Find AI agent projects")
        rows = agent_store.list_runs()
        self.assertEqual(rows[0]["id"], run_id)
        self.assertEqual(rows[0]["status"], "running")

    def test_result_is_persisted(self):
        run_id = agent_store.create_run("Summarize a page")
        agent_store.finish_run(run_id, "completed", {"findings": [{"title": "Example"}]})
        record = agent_store.read_run(run_id)
        self.assertEqual(record["status"], "completed")
        self.assertEqual(record["result"]["findings"][0]["title"], "Example")

    def test_unknown_run_returns_none(self):
        self.assertIsNone(agent_store.read_run("missing"))


if __name__ == "__main__":
    unittest.main()
