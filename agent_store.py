"""Small persistent task history for SLN Agent; uses only Python stdlib."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

_DB_PATH = Path(os.environ.get("SLN_AGENT_DB", "sln_agent.sqlite3"))
_LOCK = threading.RLock()


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(_DB_PATH), timeout=10)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=10000")
        # sqlite3's connection context manager commits or rolls back, but does not close.
        with connection:
            yield connection
    finally:
        connection.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _initialize() -> None:
    with _LOCK, _connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS agent_runs (
                id TEXT PRIMARY KEY,
                task TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                result_json TEXT NOT NULL DEFAULT '{}'
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_agent_runs_updated ON agent_runs(updated_at DESC)")


def create_run(task: str) -> str:
    _initialize()
    run_id = uuid.uuid4().hex
    now = _now()
    with _LOCK, _connect() as db:
        db.execute(
            "INSERT INTO agent_runs(id, task, status, created_at, updated_at) VALUES(?,?,?,?,?)",
            (run_id, task[:1000], "running", now, now),
        )
    return run_id


def update_run_progress(
    run_id: str,
    steps: list[dict[str, Any]],
    pending_confirmation: dict[str, Any] | None = None,
) -> None:
    """Persist bounded, user-visible steps and an optional pending approval."""
    _initialize()
    payload = json.dumps(
        {
            "steps": steps[-100:],
            "progress": True,
            "pending_confirmation": pending_confirmation,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    if len(payload.encode("utf-8")) > 64_000:
        payload = json.dumps(
            {"steps": steps[-20:], "progress": True, "truncated": True},
            ensure_ascii=False,
            separators=(",", ":"),
        )
    with _LOCK, _connect() as db:
        db.execute(
            "UPDATE agent_runs SET updated_at=?, result_json=? WHERE id=? AND status='running'",
            (_now(), payload, run_id),
        )


def finish_run(run_id: str, status: str, result: dict[str, Any]) -> None:
    _initialize()
    allowed = {"completed", "partial", "failed", "cancelled"}
    final_status = status if status in allowed else "failed"
    payload = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    # Keep the database bounded even if an upstream tool returns an unexpectedly large payload.
    if len(payload.encode("utf-8")) > 256_000:
        payload = json.dumps({"error": "result_truncated", "status": final_status}, ensure_ascii=False)
    with _LOCK, _connect() as db:
        db.execute(
            "UPDATE agent_runs SET status=?, updated_at=?, result_json=? WHERE id=?",
            (final_status, _now(), payload, run_id),
        )


def list_runs(limit: int = 20) -> list[dict[str, Any]]:
    _initialize()
    with _LOCK, _connect() as db:
        rows = db.execute(
            "SELECT id, task, status, created_at, updated_at FROM agent_runs ORDER BY updated_at DESC LIMIT ?",
            (max(1, min(int(limit), 50)),),
        ).fetchall()
    return [dict(row) for row in rows]


def read_run(run_id: str) -> dict[str, Any] | None:
    _initialize()
    with _LOCK, _connect() as db:
        row = db.execute(
            "SELECT id, task, status, created_at, updated_at, result_json FROM agent_runs WHERE id=?",
            (run_id,),
        ).fetchone()
    if row is None:
        return None
    result = dict(row)
    try:
        result["result"] = json.loads(result.pop("result_json"))
    except (TypeError, ValueError):
        result["result"] = {}
    return result
