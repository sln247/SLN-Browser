"""Small asyncio scheduler for durable, read-only web monitors."""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Callable

from monitor_store import claim_due_monitors, complete_monitor, fail_monitor

SearchFunction = Callable[[str, int], dict[str, Any]]


async def run_due_monitors_once(
    searcher: SearchFunction,
    now: datetime | str | None = None,
    batch_size: int = 3,
) -> dict[str, int]:
    """Claim and execute one bounded batch; injectable time keeps tests deterministic."""
    due = await asyncio.to_thread(claim_due_monitors, now, batch_size)
    summary = {"claimed": len(due), "completed": 0, "changed": 0, "failed": 0}
    for monitor in due:
        try:
            result = await asyncio.to_thread(searcher, monitor["query"], 10)
            if not isinstance(result, dict) or not isinstance(result.get("results"), list):
                raise ValueError("Search returned no structured results.")
            completed = await asyncio.to_thread(
                complete_monitor,
                monitor["id"],
                result["results"],
                str(result.get("summary", "")),
                now,
            )
            if completed is None:
                continue
            summary["completed"] += 1
            if completed["changed"]:
                summary["changed"] += 1
        except Exception as exc:
            await asyncio.to_thread(
                fail_monitor,
                monitor["id"],
                type(exc).__name__,
                now,
            )
            summary["failed"] += 1
    return summary


async def monitor_scheduler_loop(
    searcher: SearchFunction,
    poll_interval_seconds: int = 15,
) -> None:
    """Run due read-only checks until the owning FastAPI lifespan cancels the task."""
    while True:
        try:
            await run_due_monitors_once(searcher)
        except Exception:
            # A transient database/provider issue must not kill the scheduler task.
            pass
        await asyncio.sleep(max(5, min(int(poll_interval_seconds), 60)))
