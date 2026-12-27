"""Tests for the persistent Agent run store."""
import os
import sqlite3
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

    def test_running_run_persists_live_progress_without_finishing(self):
        run_id = agent_store.create_run("Research a topic")
        agent_store.update_run_progress(run_id, [
            {"action": "search", "status": "running", "detail": "Searching"}
        ])
        record = agent_store.read_run(run_id)
        self.assertEqual(record["status"], "running")
        self.assertTrue(record["result"]["progress"])
        self.assertEqual(record["result"]["steps"][0]["action"], "search")

    def test_pending_approval_is_persisted_with_live_progress(self):
        run_id = agent_store.create_run("Submit a public contact form")
        pending = {
            "request_id": "a" * 32,
            "action_url": "https://example.com/contact/send",
            "method": "POST",
            "submit_label": "Send message",
        }
        agent_store.update_run_progress(
            run_id,
            [{"action": "approval_required", "status": "running", "detail": "Waiting"}],
            pending_confirmation=pending,
        )
        record = agent_store.read_run(run_id)
        self.assertEqual(record["status"], "running")
        self.assertEqual(record["result"]["pending_confirmation"], pending)

    def test_findings_checkpoint_survives_later_step_only_updates(self):
        run_id = agent_store.create_run("Research a topic", "playwright_cdp")
        findings = [{
            "title": "Example",
            "url": "https://example.com",
            "source": "Example source",
            "snippet": "Saved evidence",
            "document_type": "html",
        }]
        agent_store.update_run_progress(
            run_id,
            [{"action": "extract", "status": "completed", "detail": "Read source"}],
            findings=findings,
        )
        agent_store.update_run_progress(
            run_id,
            [{"action": "synthesis", "status": "running", "detail": "Preparing answer"}],
        )
        record = agent_store.read_run(run_id)
        self.assertEqual(record["status"], "running")
        self.assertEqual(record["result"]["findings"], findings)
        self.assertEqual(record["result"]["browser_engine"], "playwright_cdp")
        self.assertEqual(record["result"]["steps"][0]["action"], "synthesis")

    def test_startup_recovery_marks_runs_partial_or_failed_and_discards_stale_approval(self):
        with_findings = agent_store.create_run("Research with evidence", "playwright_cdp")
        without_findings = agent_store.create_run("Research without evidence")
        finding = {
            "title": "Example",
            "url": "https://example.com",
            "source": "Example source",
            "snippet": "Saved evidence",
            "document_type": "html",
        }
        agent_store.update_run_progress(
            with_findings,
            [{"action": "extract", "status": "completed", "detail": "Read source"}],
            pending_confirmation={
                "request_id": "a" * 32,
                "action_url": "https://example.com/submit",
                "method": "POST",
            },
            findings=[finding],
        )
        agent_store.update_run_progress(
            without_findings,
            [{"action": "search", "status": "completed", "detail": "Searching"}],
        )

        summary = agent_store.recover_interrupted_runs()

        recovered = agent_store.read_run(with_findings)
        failed = agent_store.read_run(without_findings)
        self.assertEqual(summary, {"recovered": 2, "partial": 1, "failed": 1})
        self.assertEqual(recovered["status"], "partial")
        self.assertEqual(recovered["result"]["findings"], [finding])
        self.assertEqual(recovered["result"]["browser_engine"], "playwright_cdp")
        self.assertNotIn("pending_confirmation", recovered["result"])
        self.assertEqual(recovered["result"]["steps"][-1]["action"], "recovery")
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["result"]["findings"], [])
        self.assertEqual(failed["result"]["steps"][-1]["action"], "recovery")

    def test_progress_is_bounded_to_recent_steps(self):
        run_id = agent_store.create_run("Research a topic")
        steps = [
            {"action": "extract", "status": "completed", "detail": str(index)}
            for index in range(125)
        ]
        agent_store.update_run_progress(run_id, steps)
        record = agent_store.read_run(run_id)
        self.assertEqual(len(record["result"]["steps"]), 100)
        self.assertEqual(record["result"]["steps"][-1]["detail"], "124")

    def test_cancelled_is_a_supported_terminal_status(self):
        run_id = agent_store.create_run("Stop a task")
        agent_store.finish_run(run_id, "cancelled", {"steps": [], "findings": []})
        record = agent_store.read_run(run_id)
        self.assertEqual(record["status"], "cancelled")

    def test_unknown_run_returns_none(self):
        self.assertIsNone(agent_store.read_run("missing"))

    def test_connection_is_closed_after_success(self):
        with agent_store._connect() as db:
            connection = db
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")

    def test_connection_rolls_back_and_closes_after_error(self):
        agent_store._initialize()
        with self.assertRaisesRegex(RuntimeError, "force rollback"):
            with agent_store._connect() as db:
                db.execute(
                    "INSERT INTO agent_runs(id, task, status, created_at, updated_at) "
                    "VALUES(?,?,?,?,?)",
                    ("rollback-test", "test", "running", "now", "now"),
                )
                connection = db
                raise RuntimeError("force rollback")
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")
        with agent_store._connect() as db:
            count = db.execute(
                "SELECT COUNT(*) FROM agent_runs WHERE id=?",
                ("rollback-test",),
            ).fetchone()[0]
        self.assertEqual(count, 0)


if __name__ == "__main__":
    unittest.main()
