"""Lightweight direct CDP client for Android/Termux Chrome.

This backend talks to an already-running Chromium browser over its local
Chrome DevTools Protocol WebSocket. It avoids Playwright's bundled Node runtime.
"""
from __future__ import annotations

import base64
import json
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import requests
from fastapi import HTTPException

try:
    import websocket
except ImportError:
    websocket = None

from browser_engine import validate_public_url
from playwright_backend import (
    HIGH_RISK_FORM_WORDS,
    MAX_INPUT_LENGTH,
    MAX_PAGE_TEXT_LENGTH,
    MAX_SCREENSHOT_BYTES,
    SESSION_TTL_SECONDS,
    is_mutating_control,
    is_sensitive_field,
    validate_cdp_endpoint,
    validate_selector,
)

MAX_SESSIONS = 4
CDP_COMMAND_TIMEOUT = 10
NAVIGATION_TIMEOUT = 25
MAX_LINKS = 60
MAX_FIELDS = 30
_sessions: dict[str, "NativeCDPSession"] = {}
_sessions_lock = threading.RLock()
_pending_sessions = 0


def _endpoint_http_url() -> str:
    configured = os.getenv("SLN_BROWSER_CDP_ENDPOINT", "").strip()
    if not configured:
        raise HTTPException(503, "সার্ভারে SLN_BROWSER_CDP_ENDPOINT কনফিগার করা নেই।")
    safe = validate_cdp_endpoint(configured)
    parts = urlsplit(safe)
    if parts.scheme == "ws":
        if not parts.path.startswith("/devtools/browser/") or parts.query:
            raise HTTPException(503, "Native CDP-এর WebSocket endpoint সঠিক নয়।")
        return f"http://{parts.netloc}"
    if parts.path not in {"", "/"} or parts.query:
        raise HTTPException(503, "Native CDP endpoint-এ শুধু local host ও port গ্রহণযোগ্য।")
    return f"http://{parts.netloc}"


def _validate_browser_websocket(url: str, http_endpoint: str) -> str:
    try:
        parts = urlsplit(url)
        endpoint = urlsplit(http_endpoint)
        host = (parts.hostname or "").lower()
        port = parts.port
        endpoint_port = endpoint.port
    except ValueError as exc:
        raise HTTPException(502, "Chrome-এর DevTools WebSocket URL সঠিক নয়।") from exc
    if (
        parts.scheme != "ws"
        or host not in {"127.0.0.1", "localhost", "::1"}
        or port != endpoint_port
        or not parts.path.startswith("/devtools/browser/")
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
    ):
        raise HTTPException(502, "Chrome-এর DevTools WebSocket URL নিরাপদ loopback endpoint নয়।")
    return url


def native_cdp_status() -> dict[str, Any]:
    endpoint = os.getenv("SLN_BROWSER_CDP_ENDPOINT", "").strip()
    endpoint_valid = False
    reason = ""
    if not endpoint:
        reason = "সার্ভারে SLN_BROWSER_CDP_ENDPOINT কনফিগার করা নেই।"
    else:
        try:
            _endpoint_http_url()
            endpoint_valid = True
        except HTTPException as exc:
            reason = str(exc.detail)
    available = websocket is not None and endpoint_valid
    if websocket is None:
        reason = "Android/Termux-এর জন্য optional websocket-client dependency ইনস্টল করা নেই।"
    return {
        "id": "playwright_cdp",
        "name": "SLN Interactive (Native CDP)",
        "available": available,
        "reason": "" if available else reason,
        "capabilities": [
            "javascript", "navigate", "click", "type", "scroll", "screenshot", "extract"
        ],
    }


class CDPConnection:
    """Synchronous request/response multiplexer for one CDP browser WebSocket."""

    def __init__(self, socket: Any):
        self.socket = socket
        self._next_id = 0
        self._pending: dict[int, dict[str, Any]] = {}
        self.lock = threading.RLock()

    def send(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        session_id: str | None = None,
        timeout: float = CDP_COMMAND_TIMEOUT,
    ) -> dict[str, Any]:
        with self.lock:
            self._next_id += 1
            command_id = self._next_id
            message: dict[str, Any] = {
                "id": command_id,
                "method": method,
                "params": params or {},
            }
            if session_id:
                message["sessionId"] = session_id
            try:
                response = self._pending.pop(command_id, None)
                if response is None:
                    self.socket.settimeout(timeout)
                    self.socket.send(json.dumps(message, separators=(",", ":")))
                    deadline = time.monotonic() + timeout
                    while time.monotonic() < deadline:
                        raw = self.socket.recv()
                        if isinstance(raw, bytes):
                            raw = raw.decode("utf-8")
                        incoming = json.loads(raw)
                        if incoming.get("method") == "Fetch.requestPaused":
                            self._handle_fetch_event(incoming)
                            response = self._pending.pop(command_id, None)
                            if response is not None:
                                break
                            continue
                        incoming_id = incoming.get("id")
                        if incoming_id != command_id:
                            if isinstance(incoming_id, int):
                                self._pending[incoming_id] = incoming
                            continue
                        response = incoming
                        break
                if response is None:
                    raise HTTPException(504, "Chrome CDP command-এর সময়সীমা অতিক্রম করেছে।")
                if "error" in response:
                    error = response["error"]
                    raise HTTPException(
                        502,
                        f"Chrome CDP command ব্যর্থ হয়েছে: {str(error.get('message', 'unknown'))[:180]}",
                    )
                result = response.get("result", {})
                return result if isinstance(result, dict) else {}
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(504, "Chrome CDP response পাওয়া যায়নি বা সময়সীমা অতিক্রম করেছে।") from exc

    def _handle_fetch_event(self, event: dict[str, Any]) -> None:
        params = event.get("params", {})
        request_id = params.get("requestId")
        request = params.get("request", {})
        request_url = str(request.get("url", "")) if isinstance(request, dict) else ""
        session_id = event.get("sessionId")
        if not request_id or not session_id:
            return
        scheme = urlsplit(request_url).scheme.lower()
        if scheme in {"about", "blob", "data"}:
            method = "Fetch.continueRequest"
            command_params = {"requestId": request_id}
        else:
            try:
                safe_url = validate_public_url(request_url)
                method = "Fetch.continueRequest"
                command_params = {"requestId": request_id}
                if safe_url != request_url:
                    command_params["url"] = safe_url
            except HTTPException:
                method = "Fetch.failRequest"
                command_params = {"requestId": request_id, "errorReason": "BlockedByClient"}
        self.send(method, command_params, session_id=session_id, timeout=5)

    def close(self) -> None:
        try:
            self.socket.close()
        except Exception:
            pass


@dataclass
class NativeCDPSession:
    id: str
    target_id: str
    cdp_session_id: str
    connection: CDPConnection
    last_used: float = field(default_factory=time.monotonic)
    lock: threading.RLock = field(default_factory=threading.RLock)


def _discover_browser_websocket(http_endpoint: str) -> str:
    session = requests.Session()
    session.trust_env = False
    try:
        response = session.get(
            f"{http_endpoint}/json/version",
            timeout=(2, 4),
            allow_redirects=False,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise HTTPException(502, "Chrome CDP version response সঠিক নয়।")
        return _validate_browser_websocket(
            str(payload.get("webSocketDebuggerUrl", "")),
            http_endpoint,
        )
    except HTTPException:
        raise
    except (requests.RequestException, ValueError) as exc:
        raise HTTPException(503, "Android Chrome-এর CDP endpoint পাওয়া যায়নি।") from exc
    finally:
        session.close()


def _connect() -> CDPConnection:
    if websocket is None:
        raise HTTPException(503, "Native CDP চালাতে optional websocket-client dependency প্রয়োজন।")
    http_endpoint = _endpoint_http_url()
    browser_ws_url = _discover_browser_websocket(http_endpoint)
    try:
        socket = websocket.create_connection(
            browser_ws_url,
            timeout=CDP_COMMAND_TIMEOUT,
            enable_multithread=True,
        )
    except Exception as exc:
        raise HTTPException(503, "Android Chrome-এর CDP WebSocket-এ সংযোগ করা যায়নি।") from exc
    return CDPConnection(socket)


def _evaluate(
    session: NativeCDPSession,
    expression: str,
    *,
    timeout: float = CDP_COMMAND_TIMEOUT,
) -> Any:
    result = session.connection.send(
        "Runtime.evaluate",
        {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True,
            "userGesture": True,
        },
        session_id=session.cdp_session_id,
        timeout=timeout,
    )
    if result.get("exceptionDetails"):
        raise HTTPException(400, "পেজে JavaScript evaluation ব্যর্থ হয়েছে।")
    remote = result.get("result", {})
    if not isinstance(remote, dict):
        raise HTTPException(502, "Chrome CDP evaluation response সঠিক নয়।")
    return remote.get("value")


def _wait_ready(session: NativeCDPSession, timeout: float = NAVIGATION_TIMEOUT) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            state = _evaluate(session, "document.readyState", timeout=3)
        except HTTPException:
            state = None
        if state in {"interactive", "complete"}:
            return
        time.sleep(0.2)
    raise HTTPException(504, "ওয়েবপেজ লোড হতে সময়সীমা অতিক্রম করেছে।")


def _snapshot(session: NativeCDPSession) -> dict[str, Any]:
    expression = r"""
(() => {
  const visible = el => {
    const style = getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.display !== 'none' && style.visibility !== 'hidden'
      && rect.width > 0 && rect.height > 0;
  };
  const selectorFor = el => {
    if (el.id) return '#' + CSS.escape(el.id);
    const tag = el.tagName.toLowerCase();
    const name = el.getAttribute('name') || '';
    if (name && /^[a-zA-Z0-9_-]+$/.test(name)) return tag + '[name="' + name + '"]';
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1 && node !== document.body) {
      let part = node.tagName.toLowerCase();
      const siblings = node.parentElement
        ? Array.from(node.parentElement.children).filter(s => s.tagName === node.tagName) : [];
      if (siblings.length > 1) part += ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')';
      parts.unshift(part);
      if (node.id) { parts[0] = '#' + CSS.escape(node.id); break; }
      node = node.parentElement;
    }
    return parts.join(' > ').slice(0, 512);
  };
  return {
    title: document.title || '',
    text: document.body ? (document.body.innerText || '').slice(0, 18000) : '',
    url: location.href,
    links: Array.from(document.querySelectorAll('a[href]')).filter(visible).slice(0, 60)
      .map(a => ({text: (a.innerText || a.getAttribute('aria-label') || a.href || '').trim().slice(0, 300), url: a.href}))
      .filter(a => /^https?:/i.test(a.url)),
    fields: Array.from(document.querySelectorAll('input, textarea, [contenteditable="true"]'))
      .filter(el => visible(el) && !['password','hidden','submit','button','file','checkbox','radio','image'].includes(String(el.type || '').toLowerCase()))
      .slice(0, 30).map(el => ({
        selector: selectorFor(el), tag: el.tagName.toLowerCase(),
        type: String(el.getAttribute('type') || '').slice(0, 30),
        name: String(el.getAttribute('name') || '').slice(0, 100),
        placeholder: String(el.getAttribute('placeholder') || '').slice(0, 160),
        aria_label: String(el.getAttribute('aria-label') || '').slice(0, 160),
        autocomplete: String(el.getAttribute('autocomplete') || '').slice(0, 80),
        labels: Array.from(el.labels || []).map(label => (label.innerText || '').trim()).join(' ').slice(0, 160)
      })).filter(field => field.selector)
  };
})()
"""
    data = _evaluate(session, expression, timeout=12)
    if not isinstance(data, dict):
        raise HTTPException(502, "পেজের তথ্যের কাঠামো সঠিক নয়।")
    links = [
        {"index": index, "text": str(item.get("text") or item.get("url") or "")[:300], "url": item["url"]}
        for index, item in enumerate(data.get("links", []))
        if isinstance(item, dict) and isinstance(item.get("url"), str)
    ]
    fields = []
    for item in data.get("fields", []):
        if isinstance(item, dict) and not is_sensitive_field(item):
            fields.append(item)
    session.last_used = time.monotonic()
    return {
        "session_id": session.id,
        "engine": "playwright_cdp",
        "url": str(data.get("url", ""))[:2048],
        "title": str(data.get("title", ""))[:500],
        "text": str(data.get("text", ""))[:MAX_PAGE_TEXT_LENGTH],
        "links": links[:MAX_LINKS],
        "fields": fields[:MAX_FIELDS],
        "capabilities": native_cdp_status()["capabilities"],
    }


def _get_session(session_id: str) -> NativeCDPSession:
    with _sessions_lock:
        session = _sessions.get(session_id)
        if session is None:
            raise HTTPException(404, "Interactive browser session পাওয়া যায়নি বা মেয়াদ শেষ।")
        if time.monotonic() - session.last_used > SESSION_TTL_SECONDS:
            _sessions.pop(session_id, None)
            try:
                session.connection.send("Target.closeTarget", {"targetId": session.target_id}, timeout=2)
            except Exception:
                pass
            session.connection.close()
            raise HTTPException(404, "Interactive browser session-এর মেয়াদ শেষ।")
        return session


def _navigate(session: NativeCDPSession, url: str) -> dict[str, Any]:
    safe_url = validate_public_url(url)
    result = session.connection.send(
        "Page.navigate",
        {"url": safe_url},
        session_id=session.cdp_session_id,
        timeout=10,
    )
    if result.get("errorText"):
        raise HTTPException(502, "ওয়েবপেজে নেভিগেশন ব্যর্থ হয়েছে।")
    _wait_ready(session)
    return _snapshot(session)


def create_interactive_session(url: str) -> dict[str, Any]:
    global _pending_sessions
    safe_url = validate_public_url(url)
    status = native_cdp_status()
    if not status["available"]:
        raise HTTPException(503, status["reason"] or "Native CDP browser চালু নেই।")
    with _sessions_lock:
        expired = [
            session_id for session_id, item in _sessions.items()
            if time.monotonic() - item.last_used > SESSION_TTL_SECONDS
        ]
        for session_id in expired:
            old = _sessions.pop(session_id)
            try:
                old.connection.send("Target.closeTarget", {"targetId": old.target_id}, timeout=2)
            except Exception:
                pass
            old.connection.close()
        if len(_sessions) + _pending_sessions >= MAX_SESSIONS:
            raise HTTPException(429, "একসঙ্গে সর্বোচ্চ ৪টি interactive browser session চালানো যাবে।")
        _pending_sessions += 1

    connection: CDPConnection | None = None
    target_id = ""
    session: NativeCDPSession | None = None
    try:
        connection = _connect()
        created = connection.send("Target.createTarget", {"url": "about:blank"})
        target_id = str(created.get("targetId", ""))
        if not target_id:
            raise HTTPException(502, "Chrome নতুন tab তৈরি করতে পারেনি।")
        attached = connection.send(
            "Target.attachToTarget",
            {"targetId": target_id, "flatten": True},
        )
        cdp_session_id = str(attached.get("sessionId", ""))
        if not cdp_session_id:
            raise HTTPException(502, "Chrome tab session attach করা যায়নি।")
        connection.send("Page.enable", session_id=cdp_session_id)
        connection.send("Runtime.enable", session_id=cdp_session_id)
        connection.send(
            "Fetch.enable",
            {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]},
            session_id=cdp_session_id,
        )
        session = NativeCDPSession(uuid.uuid4().hex, target_id, cdp_session_id, connection)
        with _sessions_lock:
            _sessions[session.id] = session
        return _navigate(session, safe_url)
    except Exception:
        if session is not None:
            close_interactive_session(session.id)
        elif connection is not None:
            if target_id:
                try:
                    connection.send("Target.closeTarget", {"targetId": target_id}, timeout=2)
                except Exception:
                    pass
            connection.close()
        raise
    finally:
        with _sessions_lock:
            _pending_sessions = max(0, _pending_sessions - 1)


def _metadata(session: NativeCDPSession, selector: str) -> dict[str, Any]:
    expression = (
        "(() => { const el = document.querySelector("
        + json.dumps(selector)
        + "); if (!el) return null; const style=getComputedStyle(el); const rect=el.getBoundingClientRect(); "
        "const form=el.form || el.closest('form'); return {tag:el.tagName.toLowerCase(),"
        "type:String(el.getAttribute('type')||''),role:String(el.getAttribute('role')||''),"
        "text:String(el.innerText||el.value||'').slice(0,200),"
        "aria_label:String(el.getAttribute('aria-label')||''),value:String(el.value||''),"
        "title:String(el.getAttribute('title')||''),name:String(el.getAttribute('name')||''),"
        "placeholder:String(el.getAttribute('placeholder')||''),autocomplete:String(el.getAttribute('autocomplete')||''),"
        "contenteditable:Boolean(el.isContentEditable),"
        "labels:Array.from(el.labels||[]).map(x=>(x.innerText||'').trim()).join(' '),"
        "in_form:Boolean(form),href:el.href||'',visible:style.display!=='none'&&style.visibility!=='hidden'&&rect.width>0&&rect.height>0,"
        "disabled:Boolean(el.disabled||el.getAttribute('aria-disabled')==='true')}; })()"
    )
    result = _evaluate(session, expression)
    if not isinstance(result, dict):
        raise HTTPException(404, "নির্বাচিত CSS selector-এ কোনো element পাওয়া যায়নি।")
    return result


def click_interactive(
    session_id: str,
    selector: str | None = None,
    index: int | None = None,
    confirmed: bool = False,
) -> dict[str, Any]:
    if (selector is None) == (index is None):
        raise HTTPException(400, "একটি CSS selector অথবা link index দিতে হবে।")
    session = _get_session(session_id)
    with session.lock:
        if index is not None:
            current = _snapshot(session)
            if index < 0 or index >= len(current["links"]):
                raise HTTPException(404, "এই link index পাওয়া যায়নি।")
            return _navigate(session, current["links"][index]["url"])
        safe_selector = validate_selector(selector or "")
        metadata = _metadata(session, safe_selector)
        if not metadata.get("visible") or metadata.get("disabled"):
            raise HTTPException(400, "Hidden বা disabled control-এ click করা যাবে না।")
        if is_mutating_control(metadata) and not confirmed:
            raise HTTPException(409, "এই control website-এ পরিবর্তন ঘটাতে পারে; স্পষ্ট confirmation প্রয়োজন।")
        if metadata.get("tag") == "a" and metadata.get("href"):
            return _navigate(session, metadata["href"])
        _evaluate(
            session,
            "(() => { const el=document.querySelector(" + json.dumps(safe_selector) + "); if(!el) throw new Error('not found'); el.click(); return true; })()",
        )
        _wait_ready(session, timeout=5)
        return _snapshot(session)


def fill_interactive(
    session_id: str,
    selector: str,
    text: str,
    confirmed: bool = False,
) -> dict[str, Any]:
    safe_selector = validate_selector(selector)
    if len(text) > MAX_INPUT_LENGTH:
        raise HTTPException(413, "টাইপ করার লেখা ৪,০০০ অক্ষরের বেশি হতে পারবে না।")
    session = _get_session(session_id)
    with session.lock:
        metadata = _metadata(session, safe_selector)
        if is_sensitive_field(metadata):
            raise HTTPException(403, "Authentication বা payment field-এ লেখা পাঠানো নিরাপত্তার কারণে বন্ধ।")
        if not metadata.get("visible") or metadata.get("disabled"):
            raise HTTPException(400, "Hidden বা disabled field পূরণ করা যাবে না।")
        allowed_input_types = {
            "text", "search", "email", "url", "tel", "number",
            "date", "month", "week", "time", "datetime-local",
        }
        field_type = str(metadata.get("type", "")).lower()
        if metadata.get("tag") == "input" and field_type not in allowed_input_types:
            raise HTTPException(400, "এই ধরনের input field পূরণ করা যাবে না।")
        if metadata.get("tag") not in {"input", "textarea"} and metadata.get("role") != "textbox" and not metadata.get("contenteditable"):
            raise HTTPException(400, "শুধু text input, textarea বা contenteditable field পূরণ করা যাবে।")
        expression = (
            "(() => { const el=document.querySelector(" + json.dumps(safe_selector) + "); if(!el) throw new Error('not found'); "
            "el.focus(); const value=" + json.dumps(text) + "; "
            "if (el.isContentEditable || (el.getAttribute('role')==='textbox' && !('value' in el))) { el.textContent=value; } "
            "else { const proto=el.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype; "
            "const setter=Object.getOwnPropertyDescriptor(proto,'value').set; setter.call(el,value); } "
            "el.dispatchEvent(new Event('input',{bubbles:true})); el.dispatchEvent(new Event('change',{bubbles:true})); return true; })()"
        )
        _evaluate(session, expression)
        return _snapshot(session)


def scroll_interactive(session_id: str, delta_y: int) -> dict[str, Any]:
    if delta_y == 0 or abs(delta_y) > 5_000:
        raise HTTPException(400, "Scroll মান -৫,০০০ থেকে ৫,০০০ এর মধ্যে হতে হবে এবং শূন্য হতে পারবে না।")
    session = _get_session(session_id)
    with session.lock:
        _evaluate(session, f"window.scrollBy(0,{int(delta_y)}); window.scrollY")
        return _snapshot(session)


def screenshot_interactive(session_id: str) -> dict[str, str]:
    session = _get_session(session_id)
    with session.lock:
        result = session.connection.send(
            "Page.captureScreenshot",
            {"format": "png", "fromSurface": True, "captureBeyondViewport": False},
            session_id=session.cdp_session_id,
            timeout=12,
        )
        encoded = str(result.get("data", ""))
        if len(encoded) > (MAX_SCREENSHOT_BYTES * 4 // 3) + 8:
            raise HTTPException(413, "Screenshot ২ MB সীমা অতিক্রম করেছে।")
        try:
            image_bytes = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError) as exc:
            raise HTTPException(502, "Chrome screenshot data সঠিক নয়।") from exc
        if len(image_bytes) > MAX_SCREENSHOT_BYTES:
            raise HTTPException(413, "Screenshot ২ MB সীমা অতিক্রম করেছে।")
        session.last_used = time.monotonic()
        return {
            "session_id": session.id,
            "mime_type": "image/png",
            "base64": encoded,
        }


def inspect_form_submit(session_id: str, selector: str) -> dict[str, Any]:
    session = _get_session(session_id)
    safe_selector = validate_selector(selector)
    with session.lock:
        expression = (
            "(() => { const el=document.querySelector(" + json.dumps(safe_selector) + "); if(!el) return null; "
            "const form=el.form||el.closest('form'); const style=getComputedStyle(el); const rect=el.getBoundingClientRect(); "
            "return {tag:el.tagName.toLowerCase(),type:String(el.type||'').toLowerCase(),"
            "text:String(el.innerText||el.value||el.getAttribute('aria-label')||'').trim().slice(0,180),"
            "page_url:location.href,action_url:form?(el.formAction||form.action||location.href):'',"
            "method:form?String(el.formMethod||form.method||'get').toUpperCase():'',"
            "target:form?(el.formTarget||form.target||''):'',form_text:form?String(form.innerText||'').slice(0,600):'',"
            "in_form:Boolean(form),visible:style.display!=='none'&&style.visibility!=='hidden'&&rect.width>0&&rect.height>0,"
            "disabled:Boolean(el.disabled||el.getAttribute('aria-disabled')==='true'),"
            "controls:form?Array.from(form.querySelectorAll('input,textarea,select')).slice(0,40).map(f=>({"
            "type:f.getAttribute('type')||'',name:f.getAttribute('name')||'',placeholder:f.getAttribute('placeholder')||'',"
            "aria_label:f.getAttribute('aria-label')||'',autocomplete:f.getAttribute('autocomplete')||'',"
            "label:Array.from(f.labels||[]).map(x=>(x.innerText||'').trim()).join(' ')})):[]}; })()"
        )
        metadata = _evaluate(session, expression)
        if not isinstance(metadata, dict) or not metadata.get("in_form") or metadata.get("type") != "submit":
            raise HTTPException(400, "শুধু HTML form-এর submit control অনুমোদিত।")
        if not metadata.get("visible") or metadata.get("disabled"):
            raise HTTPException(400, "Hidden বা disabled form submit control অনুমোদিত নয়।")
        if metadata.get("method") not in {"GET", "POST"} or metadata.get("target") not in {"", "_self"}:
            raise HTTPException(400, "এই form method বা target অনুমোদিত নয়।")
        action_url = validate_public_url(str(metadata.get("action_url", "")))
        controls = metadata.get("controls", [])
        if any(isinstance(field, dict) and is_sensitive_field(field) for field in controls):
            raise HTTPException(403, "Authentication বা payment field থাকা form submit করা যাবে না।")
        risk_text = " ".join(str(metadata.get(key, "")) for key in ("text", "form_text", "action_url"))
        if HIGH_RISK_FORM_WORDS.search(risk_text):
            raise HTTPException(403, "High-risk বা account/payment form submit করা যাবে না।")
        session.last_used = time.monotonic()
        return {
            "page_url": str(metadata.get("page_url", ""))[:1000],
            "action_url": action_url[:1000],
            "method": str(metadata.get("method", "")),
            "submit_label": str(metadata.get("text", ""))[:180],
            "form_summary": " ".join(str(metadata.get("form_text", "")).split())[:400],
        }


def submit_form_interactive(
    session_id: str,
    selector: str,
    confirmed: bool = False,
    expected_details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not confirmed or not isinstance(expected_details, dict):
        raise HTTPException(409, "নির্দিষ্ট form destination ও method-এর ব্যবহারকারী অনুমোদন প্রয়োজন।")
    session = _get_session(session_id)
    with session.lock:
        current_details = inspect_form_submit(session_id, selector)
        for key in ("page_url", "action_url", "method", "submit_label"):
            if current_details.get(key) != expected_details.get(key):
                raise HTTPException(409, "Approval-এর পর form destination বা submit control বদলে গেছে; form submit করা হয়নি।")
        _evaluate(
            session,
            "(() => { const el=document.querySelector(" + json.dumps(selector) + "); if(!el) throw new Error('not found'); el.click(); return true; })()",
        )
        _wait_ready(session, timeout=8)
        return _snapshot(session)


def _close_native_session(session: NativeCDPSession) -> None:
    with session.lock:
        try:
            session.connection.send("Target.closeTarget", {"targetId": session.target_id}, timeout=3)
        except Exception:
            pass
        session.connection.close()


def close_interactive_session(session_id: str) -> bool:
    with _sessions_lock:
        session = _sessions.pop(session_id, None)
    if session is None:
        return False
    _close_native_session(session)
    return True


def shutdown_interactive_browser() -> None:
    with _sessions_lock:
        sessions = list(_sessions.values())
        _sessions.clear()
    for session in sessions:
        _close_native_session(session)
