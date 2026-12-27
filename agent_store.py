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


def create_run(task: str, browser_engine: str = "local") -> str:
    _initialize()
    run_id = uuid.uuid4().hex
    now = _now()
    metadata = json.dumps(
        {"browser_engine": browser_engine if browser_engine in {"local", "playwright_cdp"} else "local"},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    with _LOCK, _connect() as db:
        db.execute(
            "INSERT INTO agent_runs(id, task, status, created_at, updated_at, result_json) VALUES(?,?,?,?,?,?)",
            (run_id, task[:1000], "running", now, now, metadata),
        )
    return run_id


def update_run_progress(
    run_id: str,
    steps: list[dict[str, Any]],
    pending_confirmation: dict[str, Any] | None = None,
    findings: list[dict[str, Any]] | None = None,
) -> None:
    """Persist bounded live steps and the latest safe findings checkpoint."""
    _initialize()
    bounded_steps = [
        {
            "action": str(item.get("action", "agent"))[:80],
            "status": str(item.get("status", "completed"))[:24],
            "detail": str(item.get("detail", ""))[:1200],
        }
        for item in steps[-100:]
        if isinstance(item, dict)
    ]
    bounded_pending = None
    if isinstance(pending_confirmation, dict):
        bounded_pending = {
            key: str(pending_confirmation.get(key, ""))[:1000]
            for key in (
                "request_id", "page_url", "action_url", "method",
                "submit_label", "form_summary",
            )
            if key in pending_confirmation
        }
    with _LOCK, _connect() as db:
        row = db.execute(
            "SELECT result_json FROM agent_runs WHERE id=? AND status='running'",
            (run_id,),
        ).fetchone()
        if row is None:
            return
        try:
            previous = json.loads(row["result_json"] or "{}")
        except (TypeError, ValueError):
            previous = {}
        if not isinstance(previous, dict):
            previous = {}
        checkpoint = findings if findings is not None else previous.get("findings")
        bounded_findings = [
            {
                "title": str(item.get("title", ""))[:300],
                "url": str(item.get("url", ""))[:1000],
                "source": str(item.get("source", ""))[:120],
                "snippet": str(item.get("snippet", ""))[:1800],
                "document_type": str(item.get("document_type", "html"))[:20],
            }
            for item in checkpoint[-12:]
            if isinstance(item, dict) and isinstance(item.get("url"), str)
        ] if isinstance(checkpoint, list) else []
        payload: dict[str, Any] = {
            key: value for key, value in previous.items()
            if key not in {"steps", "progress", "pending_confirmation", "findings", "truncated"}
        }
        payload.update({
            "steps": bounded_steps,
            "progress": True,
            "pending_confirmation": bounded_pending,
        })
        if bounded_findings:
            payload["findings"] = bounded_findings
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 64_000:
            payload["steps"] = bounded_steps[-20:]
            payload["truncated"] = True
            encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 64_000 and bounded_findings:
            payload["findings"] = [
                {**item, "snippet": item["snippet"][:900]}
                for item in bounded_findings[-6:]
            ]
            encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 64_000:
            # Fail closed for pending approvals: an unpersistable approval is never actionable.
            if bounded_pending is not None:
                raise ValueError("Agent approval checkpoint exceeds the storage limit.")
            payload = {
                "steps": bounded_steps[-10:],
                "progress": True,
                "truncated": True,
            }
            encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        db.execute(
            "UPDATE agent_runs SET updated_at=?, result_json=? WHERE id=? AND status='running'",
            (_now(), encoded, run_id),
        )


def recover_interrupted_runs() -> dict[str, int]:
    """Turn stale running rows into resumable partial/failed runs after process restart."""
    _initialize()
    recovered = {"partial": 0, "failed": 0}
    with _LOCK, _connect() as db:
        rows = db.execute(
            "SELECT id, result_json FROM agent_runs WHERE status='running'"
        ).fetchall()
        for row in rows:
            try:
                result = json.loads(row["result_json"] or "{}")
            except (TypeError, ValueError):
                result = {}
            if not isinstance(result, dict):
                result = {}
            findings = result.get("findings")
            has_findings = isinstance(findings, list) and bool(findings)
            result["findings"] = findings if isinstance(findings, list) else []
            status = "partial" if has_findings else "failed"
            steps = result.get("steps")
            if not isinstance(steps, list):
                steps = []
            steps = steps[-99:] + [{
                "action": "recovery",
                "status": "completed" if has_findings else "failed",
                "detail": (
                    "সার্ভার পুনরায় চালু হওয়ায় আগের run থেমে গিয়েছিল; সংরক্ষিত উৎস থেকে Resume করা যাবে।"
                    if has_findings
                    else "সার্ভার পুনরায় চালু হওয়ার আগে কোনো উৎস সংরক্ষিত হয়নি; কাজটি নতুন করে চালাতে হবে।"
                ),
            }]
            result["steps"] = steps
            result["progress"] = False
            result.pop("pending_confirmation", None)
            result["status"] = status
            result["note"] = (
                "সার্ভার বন্ধ/পুনরায় চালু হওয়ার কারণে কাজটি মাঝপথে থেমেছিল। সংরক্ষিত ফলাফল অক্ষত রাখা হয়েছে; Resume করলে পুরোনো উৎস বাদ দিয়ে বাকি কাজ চলবে।"
                if has_findings
                else "সার্ভার বন্ধ/পুনরায় চালু হওয়ার কারণে কাজটি মাঝপথে থেমেছিল। কোনো উৎস checkpoint হয়নি; Resume করলে কাজটি শুরু থেকে চলবে।"
            )
            payload = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
            if len(payload.encode("utf-8")) > 256_000:
                result = {
                    "status": status,
                    "browser_engine": result.get("browser_engine", "local"),
                    "findings": findings[-12:] if has_findings else [],
                    "steps": steps[-20:],
                    "note": "Server restarted; bounded checkpoint retained.",
                }
                payload = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
            db.execute(
                "UPDATE agent_runs SET status=?, updated_at=?, result_json=? WHERE id=? AND status='running'",
                (status, _now(), payload, row["id"]),
            )
            recovered[status] += 1
    return {"recovered": sum(recovered.values()), **recovered}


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
