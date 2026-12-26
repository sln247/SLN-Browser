"""Optional TinyFish TinyAgent adapter using its official SSE REST API."""
from __future__ import annotations

import json
import os
from typing import Any

import requests
from fastapi import HTTPException

from browser_engine import validate_public_url

TINYFISH_AGENT_URL = "https://agent.tinyfish.ai/v1/automation/run-sse"
MAX_EVENT_BYTES = 1_000_000
MAX_EVENTS = 25


def _decode_event(data: str) -> dict[str, Any] | None:
    if not data or data.strip() == "[DONE]":
        return None
    try:
        value = json.loads(data)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def run_tinyfish_agent(url: str, goal: str) -> dict[str, Any]:
    """Run one user-directed TinyAgent workflow and return its terminal event."""
    api_key = os.environ.get("TINYFISH_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(503, "TinyFish integration চালু নেই। সার্ভারে TINYFISH_API_KEY সেট করুন।")
    safe_url = validate_public_url(url)
    if len(goal) > 4000:
        raise HTTPException(400, "TinyFish goal সর্বোচ্চ ৪০০০ অক্ষর হতে পারবে।")

    headers = {
        "X-API-Key": api_key,
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    events: list[dict[str, Any]] = []
    terminal: dict[str, Any] | None = None
    buffered: list[str] = []
    buffered_bytes = 0

    try:
        with requests.post(
            TINYFISH_AGENT_URL,
            headers=headers,
            json={"url": safe_url, "goal": goal},
            stream=True,
            timeout=(10, 240),
        ) as response:
            response.raise_for_status()

            def consume_event() -> bool:
                nonlocal terminal, buffered, buffered_bytes
                event = _decode_event("\n".join(buffered))
                buffered = []
                buffered_bytes = 0
                if event is None:
                    return False
                event_type = str(event.get("type", "")).upper()
                if len(events) < MAX_EVENTS:
                    events.append({
                        "type": event_type or "UPDATE",
                        "status": str(event.get("status", ""))[:40],
                        "message": str(event.get("message", event.get("purpose", event.get("detail", ""))))[:500],
                    })
                if event_type in {"COMPLETE", "ERROR", "FAILED"}:
                    terminal = event
                    return True
                return False

            for raw_line in response.iter_lines(decode_unicode=True):
                line = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else raw_line
                if not line:
                    if consume_event():
                        break
                    continue
                if line.startswith(":") or line.startswith(("event:", "id:", "retry:")):
                    continue
                if line.startswith("data:"):
                    value = line[5:].lstrip()
                    buffered_bytes += len(value.encode("utf-8"))
                    if buffered_bytes > MAX_EVENT_BYTES:
                        raise HTTPException(502, "TinyFish event response নির্ধারিত সীমা অতিক্রম করেছে।")
                    buffered.append(value)
            if terminal is None and buffered:
                consume_event()
    except requests.Timeout as exc:
        raise HTTPException(504, "TinyFish automation নির্ধারিত সময়ের মধ্যে শেষ হয়নি।") from exc
    except requests.HTTPError as exc:
        status = getattr(exc.response, "status_code", None)
        if status in (401, 403):
            detail = "TinyFish API key গ্রহণ করেনি; সার্ভারের TINYFISH_API_KEY যাচাই করুন।"
        elif status == 402:
            detail = "TinyFish wallet-এ পর্যাপ্ত credit নেই।"
        elif status == 429:
            detail = "TinyFish rate limit দিয়েছে; কিছুক্ষণ পর চেষ্টা করুন।"
        else:
            detail = f"TinyFish API অনুরোধ ব্যর্থ হয়েছে (HTTP {status or 'unknown'})."
        raise HTTPException(status if status in (401, 403, 402, 429) else 502, detail) from exc
    except requests.RequestException as exc:
        raise HTTPException(502, "TinyFish service-এ সংযোগ করা যায়নি।") from exc

    if terminal is None:
        raise HTTPException(502, "TinyFish stream terminal result ছাড়াই শেষ হয়েছে।")
    terminal_status = str(terminal.get("status", "")).upper()
    if terminal_status in {"FAILED", "CANCELLED"} or terminal.get("error"):
        error = terminal.get("error")
        if isinstance(error, dict):
            message = str(error.get("message", error.get("code", "TinyFish automation ব্যর্থ হয়েছে।")))
        else:
            message = str(error or "TinyFish automation ব্যর্থ হয়েছে।")
        raise HTTPException(502, message[:500])
    return {
        "provider": "tinyfish_tinyagent",
        "status": str(terminal.get("status", "COMPLETED")).lower(),
        "run_id": str(terminal.get("run_id", ""))[:160],
        "result": terminal.get("result"),
        "events": events,
    }



def prepare_tinyfish_request(url: str, goal: str) -> tuple[str, str]:
    """Validate the request before response headers are sent and return URL/key."""
    api_key = os.environ.get("TINYFISH_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(503, "TinyFish integration চালু নেই। সার্ভারে TINYFISH_API_KEY সেট করুন।")
    if len(goal) > 4000:
        raise HTTPException(400, "TinyFish goal সর্বোচ্চ ৪০০০ অক্ষর হতে পারবে।")
    return validate_public_url(url), api_key


def _sse_frame(event: dict[str, Any]) -> str:
    return "data: " + json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n\n"


def stream_tinyfish_agent(url: str, goal: str, api_key: str):
    """Yield TinyFish SSE events as they arrive, without buffering the whole run."""
    headers = {
        "X-API-Key": api_key,
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    buffered: list[str] = []
    buffered_bytes = 0
    yielded_events = 0
    terminal_seen = False

    try:
        with requests.post(
            TINYFISH_AGENT_URL,
            headers=headers,
            json={"url": url, "goal": goal},
            stream=True,
            timeout=(10, 240),
        ) as response:
            response.raise_for_status()

            def decode_buffer() -> dict[str, Any] | None:
                nonlocal buffered, buffered_bytes
                event = _decode_event("\n".join(buffered))
                buffered = []
                buffered_bytes = 0
                return event

            for raw_line in response.iter_lines(decode_unicode=True):
                line = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else raw_line
                if not line:
                    event = decode_buffer()
                    if event is None:
                        continue
                    event_type = str(event.get("type", "")).upper()
                    if yielded_events < 100 or event_type in {"COMPLETE", "ERROR", "FAILED"}:
                        yield _sse_frame(event)
                        yielded_events += 1
                    if event_type in {"COMPLETE", "ERROR", "FAILED"}:
                        terminal_seen = True
                        return
                    continue
                if line.startswith(":") or line.startswith(("event:", "id:", "retry:")):
                    continue
                if line.startswith("data:"):
                    value = line[5:].lstrip()
                    buffered_bytes += len(value.encode("utf-8"))
                    if buffered_bytes > MAX_EVENT_BYTES:
                        yield _sse_frame({"type": "ERROR", "message": "TinyFish event response নির্ধারিত সীমা অতিক্রম করেছে।"})
                        return
                    buffered.append(value)

            if buffered:
                event = decode_buffer()
                if event is not None:
                    event_type = str(event.get("type", "")).upper()
                    yield _sse_frame(event)
                    if event_type in {"COMPLETE", "ERROR", "FAILED"}:
                        terminal_seen = True
                        return
    except requests.Timeout:
        yield _sse_frame({"type": "ERROR", "message": "TinyFish automation নির্ধারিত সময়ের মধ্যে শেষ হয়নি।"})
        return
    except requests.HTTPError as exc:
        status = getattr(exc.response, "status_code", None)
        if status in (401, 403):
            detail = "TinyFish API key গ্রহণ করেনি; সার্ভারের TINYFISH_API_KEY যাচাই করুন।"
        elif status == 402:
            detail = "TinyFish wallet-এ পর্যাপ্ত credit নেই।"
        elif status == 429:
            detail = "TinyFish rate limit দিয়েছে; কিছুক্ষণ পর চেষ্টা করুন।"
        else:
            detail = f"TinyFish API অনুরোধ ব্যর্থ হয়েছে (HTTP {status or 'unknown'})."
        yield _sse_frame({"type": "ERROR", "message": detail})
        return
    except requests.RequestException:
        yield _sse_frame({"type": "ERROR", "message": "TinyFish service-এ সংযোগ করা যায়নি।"})
        return

    if not terminal_seen:
        yield _sse_frame({"type": "ERROR", "message": "TinyFish stream terminal result ছাড়াই শেষ হয়েছে।"})
