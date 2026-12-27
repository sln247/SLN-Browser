"""Persistent Dataset Builder job metadata and results (SQLite standard library)."""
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
_MAX_RESULT_BYTES = 220_000
_MAX_RETAINED_JOBS = 100
_MAX_ACTIVE_JOBS = 2


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(_DB_PATH), timeout=10)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=10000")
        with connection:
            yield connection
    finally:
        connection.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _initialize() -> None:
    with _LOCK, _connect() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS dataset_jobs (
                id TEXT PRIMARY KEY,
                query TEXT NOT NULL,
                fields_json TEXT NOT NULL,
                agent_run_id TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                result_json TEXT NOT NULL DEFAULT '{}'
            )
            """
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_dataset_jobs_updated "
            "ON dataset_jobs(updated_at DESC)"
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_dataset_jobs_status "
            "ON dataset_jobs(status, updated_at DESC)"
        )


def _decode(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    try:
        item["fields"] = json.loads(item.pop("fields_json", "[]"))
    except (TypeError, ValueError):
        item["fields"] = []
    try:
        item["result"] = json.loads(item.pop("result_json", "{}"))
    except (TypeError, ValueError):
        item["result"] = {}
    item["row_count"] = int(item["result"].get("row_count", 0)) if isinstance(item["result"], dict) else 0
    return item


def create_dataset_job(query: str, fields: list[str]) -> dict[str, Any]:
    _initialize()
    job_id = uuid.uuid4().hex
    now = _now()
    encoded_fields = json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
    with _LOCK, _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        active_count = db.execute(
            "SELECT COUNT(*) FROM dataset_jobs WHERE status IN ('queued', 'running')"
        ).fetchone()[0]
        if active_count >= _MAX_ACTIVE_JOBS:
            raise ValueError("একসঙ্গে সর্বোচ্চ ২টি Dataset job চালানো যাবে।")
        db.execute(
            """
            INSERT INTO dataset_jobs(
                id, query, fields_json, status, created_at, updated_at
            ) VALUES(?,?,?,?,?,?)
            """,
            (job_id, query[:300], encoded_fields, "queued", now, now),
        )
        db.execute(
            """
            DELETE FROM dataset_jobs WHERE id IN (
                SELECT id FROM dataset_jobs
                WHERE status IN ('completed', 'partial', 'failed', 'cancelled')
                ORDER BY updated_at DESC LIMIT -1 OFFSET ?
            )
            """,
            (_MAX_RETAINED_JOBS,),
        )
        row = db.execute("SELECT * FROM dataset_jobs WHERE id=?", (job_id,)).fetchone()
    return _decode(row)


def attach_agent_run(job_id: str, agent_run_id: str) -> bool:
    _initialize()
    with _LOCK, _connect() as db:
        cursor = db.execute(
            """
            UPDATE dataset_jobs SET agent_run_id=?, status='running', updated_at=?
            WHERE id=? AND status='queued'
            """,
            (agent_run_id, _now(), job_id),
        )
    return cursor.rowcount == 1


def finish_dataset_job(
    job_id: str,
    status: str,
    result: dict[str, Any],
) -> bool:
    _initialize()
    final_status = status if status in {"completed", "partial", "failed", "cancelled"} else "failed"
    encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > _MAX_RESULT_BYTES:
        encoded = json.dumps({
            "status": "partial",
            "error": "dataset_result_truncated",
            "fields": result.get("fields", [])[:12],
            "rows": result.get("rows", [])[:4],
            "row_count": min(4, len(result.get("rows", []))),
            "note": "Dataset result was shortened to remain within the local storage limit.",
        }, ensure_ascii=False, separators=(",", ":"))
        final_status = "partial"
    with _LOCK, _connect() as db:
        cursor = db.execute(
            """
            UPDATE dataset_jobs SET status=?, updated_at=?, result_json=?
            WHERE id=?
            """,
            (final_status, _now(), encoded, job_id),
        )
    return cursor.rowcount == 1


def list_dataset_jobs(limit: int = 20) -> list[dict[str, Any]]:
    _initialize()
    with _LOCK, _connect() as db:
        rows = db.execute(
            """
            SELECT id, query, fields_json, agent_run_id, status, created_at, updated_at, result_json
            FROM dataset_jobs ORDER BY updated_at DESC LIMIT ?
            """,
            (max(1, min(int(limit), 50)),),
        ).fetchall()
    return [_decode(row) for row in rows]


def list_active_dataset_jobs() -> list[dict[str, Any]]:
    _initialize()
    with _LOCK, _connect() as db:
        rows = db.execute(
            """
            SELECT id, query, fields_json, agent_run_id, status, created_at, updated_at, result_json
            FROM dataset_jobs WHERE status IN ('queued', 'running')
            ORDER BY created_at ASC LIMIT 50
            """
        ).fetchall()
    return [_decode(row) for row in rows]


def read_dataset_job(job_id: str) -> dict[str, Any] | None:
    _initialize()
    with _LOCK, _connect() as db:
        row = db.execute("SELECT * FROM dataset_jobs WHERE id=?", (job_id,)).fetchone()
    return _decode(row) if row is not None else None


def delete_dataset_job(job_id: str) -> bool:
    _initialize()
    with _LOCK, _connect() as db:
        cursor = db.execute(
            "DELETE FROM dataset_jobs WHERE id=? AND status!='running'",
            (job_id,),
        )
    return cursor.rowcount == 1
