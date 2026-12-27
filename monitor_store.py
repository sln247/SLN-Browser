"""Durable read-only web monitors stored in the existing SLN SQLite database."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

_DB_PATH = Path(os.environ.get("SLN_AGENT_DB", "sln_agent.sqlite3"))
_LOCK = threading.RLock()
_MAX_EVENTS_PER_MONITOR = 20
_MAX_SNAPSHOT_ITEMS = 10
_MAX_ACTIVE_MONITORS = 20
_LEASE_MINUTES = 10


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(_DB_PATH), timeout=10)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=10000")
        connection.execute("PRAGMA foreign_keys=ON")
        with connection:
            yield connection
    finally:
        connection.close()


def _as_utc(value: datetime | str | None = None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value)
    else:
        parsed = value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _iso(value: datetime | str | None = None) -> str:
    return _as_utc(value).isoformat()


def _initialize() -> None:
    with _LOCK, _connect() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS web_monitors (
                id TEXT PRIMARY KEY,
                query TEXT NOT NULL,
                interval_minutes INTEGER NOT NULL CHECK(interval_minutes BETWEEN 15 AND 10080),
                status TEXT NOT NULL CHECK(status IN ('active', 'paused')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                next_run_at TEXT NOT NULL,
                last_run_at TEXT,
                lease_until TEXT,
                last_hash TEXT NOT NULL DEFAULT '',
                last_snapshot_json TEXT NOT NULL DEFAULT '[]',
                last_summary TEXT NOT NULL DEFAULT '',
                last_error TEXT NOT NULL DEFAULT '',
                run_count INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_web_monitors_due "
            "ON web_monitors(status, next_run_at, lease_until)"
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS web_monitor_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                monitor_id TEXT NOT NULL,
                checked_at TEXT NOT NULL,
                changed INTEGER NOT NULL,
                snapshot_json TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                FOREIGN KEY(monitor_id) REFERENCES web_monitors(id) ON DELETE CASCADE
            )
            """
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_web_monitor_events "
            "ON web_monitor_events(monitor_id, checked_at DESC)"
        )


def _decode_monitor(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    try:
        item["last_snapshot"] = json.loads(item.pop("last_snapshot_json", "[]"))
    except (TypeError, ValueError):
        item["last_snapshot"] = []
    return item


def create_monitor(query: str, interval_minutes: int) -> dict[str, Any]:
    normalized_query = query.strip()
    if not 3 <= len(normalized_query) <= 300:
        raise ValueError("Monitor query must contain 3 to 300 characters.")
    if not 15 <= int(interval_minutes) <= 10080:
        raise ValueError("Monitor interval must be between 15 minutes and 7 days.")
    _initialize()
    monitor_id = uuid.uuid4().hex
    now = _iso()
    with _LOCK, _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        active_count = db.execute(
            "SELECT COUNT(*) FROM web_monitors WHERE status='active'"
        ).fetchone()[0]
        if active_count >= _MAX_ACTIVE_MONITORS:
            raise ValueError("At most 20 active monitors are allowed.")
        db.execute(
            """
            INSERT INTO web_monitors(
                id, query, interval_minutes, status, created_at, updated_at, next_run_at
            ) VALUES(?,?,?,?,?,?,?)
            """,
            (monitor_id, normalized_query, interval_minutes, "active", now, now, now),
        )
        row = db.execute("SELECT * FROM web_monitors WHERE id=?", (monitor_id,)).fetchone()
    return _decode_monitor(row)


def list_monitors(limit: int = 20) -> list[dict[str, Any]]:
    _initialize()
    with _LOCK, _connect() as db:
        rows = db.execute(
            "SELECT * FROM web_monitors ORDER BY updated_at DESC LIMIT ?",
            (max(1, min(int(limit), 50)),),
        ).fetchall()
    return [_decode_monitor(row) for row in rows]


def read_monitor(monitor_id: str, history_limit: int = 10) -> dict[str, Any] | None:
    _initialize()
    with _LOCK, _connect() as db:
        row = db.execute("SELECT * FROM web_monitors WHERE id=?", (monitor_id,)).fetchone()
        if row is None:
            return None
        events = db.execute(
            """
            SELECT id, checked_at, changed, snapshot_json, summary
            FROM web_monitor_events WHERE monitor_id=?
            ORDER BY checked_at DESC LIMIT ?
            """,
            (monitor_id, max(1, min(int(history_limit), _MAX_EVENTS_PER_MONITOR))),
        ).fetchall()
    result = _decode_monitor(row)
    result["history"] = []
    for event in events:
        item = dict(event)
        item["changed"] = bool(item["changed"])
        try:
            item["snapshot"] = json.loads(item.pop("snapshot_json"))
        except (TypeError, ValueError):
            item["snapshot"] = []
        result["history"].append(item)
    return result


def claim_due_monitors(
    now: datetime | str | None = None,
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Atomically lease due monitors so multiple workers cannot claim the same run."""
    _initialize()
    current = _as_utc(now)
    current_text = current.isoformat()
    lease_text = (current + timedelta(minutes=_LEASE_MINUTES)).isoformat()
    claimed: list[dict[str, Any]] = []
    with _LOCK, _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute(
            """
            SELECT * FROM web_monitors
            WHERE status='active' AND next_run_at<=?
              AND (lease_until IS NULL OR lease_until<=?)
            ORDER BY next_run_at ASC LIMIT ?
            """,
            (current_text, current_text, max(1, min(int(limit), 10))),
        ).fetchall()
        for row in rows:
            next_run = (current + timedelta(minutes=int(row["interval_minutes"]))).isoformat()
            cursor = db.execute(
                """
                UPDATE web_monitors SET lease_until=?, next_run_at=?, updated_at=?
                WHERE id=? AND status='active'
                  AND (lease_until IS NULL OR lease_until<=?)
                """,
                (lease_text, next_run, current_text, row["id"], current_text),
            )
            if cursor.rowcount == 1:
                item = _decode_monitor(row)
                item["lease_until"] = lease_text
                item["next_run_at"] = next_run
                claimed.append(item)
    return claimed


def complete_monitor(
    monitor_id: str,
    snapshot: list[dict[str, Any]],
    summary: str = "",
    now: datetime | str | None = None,
) -> dict[str, Any] | None:
    _initialize()
    bounded = [
        {
            "title": str(item.get("title", ""))[:300],
            "url": str(item.get("url", ""))[:1000],
            "source": str(item.get("source", ""))[:120],
            "snippet": str(item.get("snippet", ""))[:1200],
        }
        for item in snapshot[:_MAX_SNAPSHOT_ITEMS]
        if isinstance(item, dict) and isinstance(item.get("url"), str)
    ]
    encoded_snapshot = json.dumps(bounded, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(encoded_snapshot.encode("utf-8")).hexdigest()
    checked_at = _iso(now)
    with _LOCK, _connect() as db:
        row = db.execute(
            "SELECT last_hash, interval_minutes, status FROM web_monitors WHERE id=?",
            (monitor_id,),
        ).fetchone()
        if row is None:
            return None
        changed = bool(row["last_hash"] and row["last_hash"] != digest)
        next_run = (
            (_as_utc(checked_at) + timedelta(minutes=int(row["interval_minutes"]))).isoformat()
            if row["status"] == "active" else None
        )
        db.execute(
            """
            UPDATE web_monitors
            SET last_run_at=?, updated_at=?, lease_until=NULL, last_hash=?,
                last_snapshot_json=?, last_summary=?, last_error='', run_count=run_count+1,
                next_run_at=COALESCE(?, next_run_at)
            WHERE id=?
            """,
            (checked_at, checked_at, digest, encoded_snapshot, summary[:1600], next_run, monitor_id),
        )
        db.execute(
            """
            INSERT INTO web_monitor_events(monitor_id, checked_at, changed, snapshot_json, summary)
            VALUES(?,?,?,?,?)
            """,
            (monitor_id, checked_at, int(changed), encoded_snapshot, summary[:1600]),
        )
        db.execute(
            """
            DELETE FROM web_monitor_events WHERE monitor_id=? AND id NOT IN (
                SELECT id FROM web_monitor_events WHERE monitor_id=?
                ORDER BY checked_at DESC LIMIT ?
            )
            """,
            (monitor_id, monitor_id, _MAX_EVENTS_PER_MONITOR),
        )
        updated = db.execute("SELECT * FROM web_monitors WHERE id=?", (monitor_id,)).fetchone()
    return {**_decode_monitor(updated), "changed": changed}


def fail_monitor(
    monitor_id: str,
    error: str,
    now: datetime | str | None = None,
) -> None:
    _initialize()
    checked_at = _iso(now)
    with _LOCK, _connect() as db:
        row = db.execute(
            "SELECT interval_minutes, status FROM web_monitors WHERE id=?",
            (monitor_id,),
        ).fetchone()
        if row is None:
            return
        next_run = (
            (_as_utc(checked_at) + timedelta(minutes=int(row["interval_minutes"]))).isoformat()
            if row["status"] == "active" else None
        )
        db.execute(
            """
            UPDATE web_monitors
            SET last_run_at=?, updated_at=?, lease_until=NULL, last_error=?,
                next_run_at=COALESCE(?, next_run_at)
            WHERE id=?
            """,
            (checked_at, checked_at, error[:300], next_run, monitor_id),
        )


def set_monitor_status(monitor_id: str, status: str) -> dict[str, Any] | None:
    if status not in {"active", "paused"}:
        raise ValueError("Unsupported monitor status.")
    _initialize()
    now = _iso()
    with _LOCK, _connect() as db:
        cursor = db.execute(
            """
            UPDATE web_monitors SET status=?, updated_at=?,
                next_run_at=CASE WHEN ?='active' THEN ? ELSE next_run_at END
            WHERE id=?
            """,
            (status, now, status, now, monitor_id),
        )
        if cursor.rowcount != 1:
            return None
        row = db.execute("SELECT * FROM web_monitors WHERE id=?", (monitor_id,)).fetchone()
    return _decode_monitor(row)


def delete_monitor(monitor_id: str) -> bool:
    _initialize()
    with _LOCK, _connect() as db:
        cursor = db.execute("DELETE FROM web_monitors WHERE id=?", (monitor_id,))
    return cursor.rowcount == 1
