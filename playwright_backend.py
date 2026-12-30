from __future__ import annotations

import asyncio
import concurrent.futures
import base64
import ipaddress
import os
import re
import time
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from fastapi import HTTPException

from browser_engine import validate_public_url

try:
    from playwright.async_api import TimeoutError as PlaywrightTimeoutError
    from playwright.async_api import async_playwright
except ImportError:  # Playwright stays optional for the lightweight Termux install.
    async_playwright = None

    class PlaywrightTimeoutError(Exception):
        pass


MAX_SESSIONS = 4
SESSION_TTL_SECONDS = 30 * 60
MAX_SELECTOR_LENGTH = 512
MAX_INPUT_LENGTH = 4_000
MAX_PAGE_TEXT_LENGTH = 18_000
MAX_SCREENSHOT_BYTES = 2_000_000
NAVIGATION_TIMEOUT_MS = 25_000
ACTION_TIMEOUT_MS = 10_000
DANGEROUS_ACTION_WORDS = re.compile(
    r"\b(submit|send|buy|purchase|pay|checkout|delete|remove|cancel|confirm|"
    r"book|reserve|order|publish|post|transfer|withdraw|login|log in)\b",
    re.IGNORECASE,
)
SENSITIVE_FIELD_WORDS = re.compile(
    r"\b(password|passcode|one.time.code|otp|verification code|security code|"
    r"cvv\d*|cvc\d*|cc number|credit card|debit card|card number|bank account|routing number|"
    r"account number|social security|ssn|national id|pin)\b",
    re.IGNORECASE,
)
HIGH_RISK_FORM_WORDS = re.compile(
    r"\b(payment|credit card|debit card|bank|transfer|withdraw|delete|remove|"
    r"password|login|log in|sign in|sign up|purchase|checkout|buy now|subscribe|"
    r"account|order|refund)\b",
    re.IGNORECASE,
)

_playwright_manager: Any = None
_browser: Any = None
_sessions: dict[str, "InteractiveBrowserSession"] = {}
_sessions_lock = asyncio.Lock()
_browser_lock = asyncio.Lock()
_browser_loop: asyncio.AbstractEventLoop | None = None
_browser_loop_thread: threading.Thread | None = None
_browser_loop_guard = threading.Lock()


def _browser_loop_main(loop: asyncio.AbstractEventLoop, ready: threading.Event) -> None:
    asyncio.set_event_loop(loop)
    ready.set()
    loop.run_forever()
    pending = asyncio.all_tasks(loop)
    for task in pending:
        task.cancel()
    if pending:
        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
    loop.close()


def _ensure_browser_loop() -> asyncio.AbstractEventLoop:
    global _browser_loop, _browser_loop_thread
    with _browser_loop_guard:
        if _browser_loop is not None and _browser_loop.is_running():
            return _browser_loop
        loop = asyncio.new_event_loop()
        ready = threading.Event()
        thread = threading.Thread(
            target=_browser_loop_main,
            args=(loop, ready),
            name="sln-playwright-loop",
            daemon=True,
        )
        thread.start()
        if not ready.wait(timeout=5):
            raise RuntimeError("Interactive browser event loop did not start.")
        _browser_loop = loop
        _browser_loop_thread = thread
        return loop


def run_browser_coroutine(coroutine: Any, timeout: float = 45) -> Any:
    """Run every Playwright operation on one dedicated loop, safe for sync agent tools."""
    loop = _ensure_browser_loop()
    if threading.current_thread() is _browser_loop_thread:
        raise RuntimeError("Browser loop cannot synchronously wait on itself.")
    future = asyncio.run_coroutine_threadsafe(coroutine, loop)
    try:
        return future.result(timeout=timeout)
    except concurrent.futures.TimeoutError as exc:
        future.cancel()
        raise HTTPException(504, "Interactive browser action timed out.") from exc


def stop_browser_loop() -> None:
    """Stop the dedicated Playwright loop after all sessions have been closed."""
    global _browser_loop, _browser_loop_thread
    with _browser_loop_guard:
        loop = _browser_loop
        thread = _browser_loop_thread
        if loop is None:
            return
        if loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        if thread is not None and thread.is_alive():
            thread.join(timeout=5)
        _browser_loop = None
        _browser_loop_thread = None


def validate_cdp_endpoint(endpoint: str) -> str:
    """Allow only a local Chromium CDP endpoint (including ADB loopback forwards).

    The CDP endpoint grants browser-level control. It must never point to an
    arbitrary remote host, and credentials embedded in URLs are not accepted.
    """
    value = endpoint.strip()
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").rstrip(".").lower()
        port = parts.port
    except ValueError as exc:
        raise HTTPException(503, "CDP endpoint-এর URL সঠিক নয়।") from exc

    if parts.scheme not in {"http", "ws"} or not host:
        raise HTTPException(503, "CDP endpoint-এ শুধু http:// বা ws:// loopback URL ব্যবহার করা যাবে।")
    if parts.username or parts.password or parts.fragment:
        raise HTTPException(503, "CDP endpoint-এ credentials বা URL fragment ব্যবহার করা যাবে না।")
    if port is None or not 1 <= port <= 65535:
        raise HTTPException(503, "CDP endpoint-এ বৈধ port দিতে হবে।")

    is_loopback_host = host == "localhost"
    if not is_loopback_host:
        try:
            is_loopback_host = ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_loopback_host = False
    if not is_loopback_host:
        raise HTTPException(503, "নিরাপত্তার কারণে CDP endpoint অবশ্যই localhost/loopback হতে হবে।")
    return value


def _native_cdp_enabled() -> bool:
    return os.getenv("SLN_BROWSER_CDP_ENGINE", "").strip().lower() == "native"


async def _run_native_cdp(function_name: str, *args: Any, **kwargs: Any) -> Any:
    from native_cdp_backend import (
        click_interactive as native_click,
        close_interactive_session as native_close,
        create_interactive_session as native_create,
        fill_interactive as native_fill,
        inspect_form_submit as native_inspect,
        screenshot_interactive as native_screenshot,
        scroll_interactive as native_scroll,
        shutdown_interactive_browser as native_shutdown,
        submit_form_interactive as native_submit,
    )
    functions = {
        "create": native_create,
        "click": native_click,
        "fill": native_fill,
        "inspect": native_inspect,
        "submit": native_submit,
        "scroll": native_scroll,
        "screenshot": native_screenshot,
        "close": native_close,
        "shutdown": native_shutdown,
    }
    function = functions.get(function_name)
    if function is None:
        raise RuntimeError("Unsupported native CDP operation.")
    return await asyncio.to_thread(function, *args, **kwargs)


def interactive_browser_status() -> dict[str, Any]:
    """Return capabilities without exposing the configured CDP endpoint."""
    if _native_cdp_enabled():
        from native_cdp_backend import native_cdp_status
        return native_cdp_status()
    endpoint = os.getenv("SLN_BROWSER_CDP_ENDPOINT", "").strip()
    endpoint_configured = bool(endpoint)
    endpoint_valid = False
    endpoint_error = ""
    if endpoint_configured:
        try:
            validate_cdp_endpoint(endpoint)
            endpoint_valid = True
        except HTTPException as exc:
            endpoint_error = str(exc.detail)
    package_available = async_playwright is not None
    available = endpoint_valid and package_available
    if not package_available:
        reason = "ঐচ্ছিক Playwright package ইনস্টল করা নেই।"
    elif not endpoint_configured:
        reason = "সার্ভারে SLN_BROWSER_CDP_ENDPOINT কনফিগার করা নেই।"
    elif not endpoint_valid:
        reason = endpoint_error
    else:
        reason = ""
    return {
        "id": "playwright_cdp",
        "name": "SLN Interactive (Playwright/CDP)",
        "available": available,
        "reason": reason,
        "capabilities": [
            "javascript",
            "navigate",
            "click",
            "type",
            "scroll",
            "screenshot",
            "extract",
        ],
    }


def validate_selector(selector: str) -> str:
    value = selector.strip()
    if not value or len(value) > MAX_SELECTOR_LENGTH:
        raise HTTPException(400, "CSS selector খালি অথবা অনুমোদিত সীমার চেয়ে বড়।")
    return value


def is_mutating_control(metadata: dict[str, Any]) -> bool:
    """Conservatively identify controls that may submit or change website data."""
    tag = str(metadata.get("tag", "")).lower()
    input_type = str(metadata.get("type", "")).lower()
    role = str(metadata.get("role", "")).lower()
    label = " ".join(
        str(metadata.get(key, "")) for key in ("text", "aria_label", "value", "title")
    )
    if input_type in {"submit", "image", "password"}:
        return True
    if tag == "form":
        return True
    if tag in {"button", "input"} and metadata.get("in_form"):
        return True
    if role == "button" and DANGEROUS_ACTION_WORDS.search(label):
        return True
    return bool(DANGEROUS_ACTION_WORDS.search(label))


def is_sensitive_field(metadata: dict[str, Any]) -> bool:
    """Identify authentication, one-time-code and payment fields before typing."""
    field_type = str(metadata.get("type", "")).strip().lower()
    autocomplete = str(metadata.get("autocomplete", "")).strip().lower()
    if field_type == "password":
        return True
    if autocomplete in {
        "username", "current-password", "new-password", "one-time-code",
        "cc-name", "cc-number", "cc-exp", "cc-exp-month", "cc-exp-year", "cc-csc",
    }:
        return True
    label = " ".join(
        str(metadata.get(key, ""))
        for key in ("name", "aria_label", "placeholder", "title", "label", "labels", "text")
    )
    label = re.sub(r"[_-]+", " ", label)
    return bool(SENSITIVE_FIELD_WORDS.search(label))


async def _guard_route(route: Any) -> None:
    """Block private-network and unsupported-protocol requests made by the page."""
    request_url = route.request.url
    scheme = urlsplit(request_url).scheme.lower()
    if scheme in {"data", "blob", "about"}:
        await route.continue_()
        return
    if scheme in {"ws", "wss"}:
        parts = urlsplit(request_url)
        mapped = urlunsplit(
            ("https" if scheme == "wss" else "http", parts.netloc, parts.path or "/", parts.query, "")
        )
        try:
            await asyncio.to_thread(validate_public_url, mapped)
        except HTTPException:
            await route.abort()
            return
        await route.continue_()
        return
    if scheme not in {"http", "https"}:
        await route.abort()
        return
    try:
        await asyncio.to_thread(validate_public_url, request_url)
    except HTTPException:
        await route.abort()
        return
    await route.continue_()


async def _get_browser() -> Any:
    global _playwright_manager, _browser
    async with _browser_lock:
        endpoint = os.getenv("SLN_BROWSER_CDP_ENDPOINT", "").strip()
        if not endpoint:
            raise HTTPException(503, "Interactive browser চালু নেই: CDP endpoint কনফিগার করা হয়নি।")
        endpoint = validate_cdp_endpoint(endpoint)
        if async_playwright is None:
            raise HTTPException(503, "Interactive browser চালু নেই: optional Playwright package ইনস্টল করা হয়নি।")
        if _browser is not None:
            try:
                if _browser.is_connected():
                    return _browser
            except Exception:
                _browser = None
        try:
            _playwright_manager = async_playwright()
            playwright = await _playwright_manager.start()
            _browser = await playwright.chromium.connect_over_cdp(endpoint, timeout=10_000)
            return _browser
        except Exception as exc:
            if _playwright_manager is not None:
                try:
                    await _playwright_manager.stop()
                except Exception:
                    pass
            _playwright_manager = None
            _browser = None
            raise HTTPException(503, "Interactive browser-এর CDP সংযোগ স্থাপন করা যায়নি।") from exc

@dataclass
class InteractiveBrowserSession:
    id: str
    context: Any
    page: Any
    last_used: float = field(default_factory=time.monotonic)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def snapshot(self) -> dict[str, Any]:
        try:
            page_data = await self.page.evaluate(
                """() => ({
                    title: document.title || '',
                    text: document.body ? document.body.innerText : '',
                    links: Array.from(document.querySelectorAll('a[href]'))
                        .slice(0, 60)
                        .map((a) => ({
                            text: (a.innerText || a.getAttribute('aria-label') || a.href || '').trim().slice(0, 300),
                            url: a.href
                        }))
                        .filter((a) => /^https?:/i.test(a.url)),
                    fields: Array.from(document.querySelectorAll('input, textarea, [contenteditable="true"]'))
                        .filter((el) => {
                            const type = String(el.getAttribute('type') || '').toLowerCase();
                            const style = window.getComputedStyle(el);
                            const rect = el.getBoundingClientRect();
                            return !['password', 'hidden', 'submit', 'button', 'file', 'checkbox', 'radio', 'image'].includes(type)
                                && style.display !== 'none'
                                && style.visibility !== 'hidden'
                                && rect.width > 0
                                && rect.height > 0;
                        })
                        .slice(0, 30)
                        .map((el) => {
                            const tag = el.tagName.toLowerCase();
                            const name = el.getAttribute('name') || '';
                            let selector = '';
                            if (el.id) {
                                selector = '#' + CSS.escape(el.id);
                            } else if (name && /^[a-zA-Z0-9_-]+$/.test(name)) {
                                selector = tag + '[name="' + name + '"]';
                            } else {
                                const parts = [];
                                let node = el;
                                while (node && node.nodeType === 1 && node !== document.body) {
                                    let part = node.tagName.toLowerCase();
                                    const siblings = node.parentElement
                                        ? Array.from(node.parentElement.children).filter((s) => s.tagName === node.tagName)
                                        : [];
                                    if (siblings.length > 1) part += ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')';
                                    parts.unshift(part);
                                    if (node.id) {
                                        parts[0] = '#' + CSS.escape(node.id);
                                        break;
                                    }
                                    node = node.parentElement;
                                }
                                selector = parts.join(' > ');
                            }
                            return {
                                selector: selector.slice(0, 512),
                                tag,
                                type: String(el.getAttribute('type') || '').slice(0, 30),
                                name: name.slice(0, 100),
                                placeholder: String(el.getAttribute('placeholder') || '').slice(0, 160),
                                aria_label: String(el.getAttribute('aria-label') || '').slice(0, 160),
                                autocomplete: String(el.getAttribute('autocomplete') || '').slice(0, 80),
                                label: Array.from(el.labels || []).map((label) => (label.innerText || '').trim()).join(' ').slice(0, 160)
                            };
                        })
                        .filter((field) => Boolean(field.selector))
                })"""
            )
        except PlaywrightTimeoutError as exc:
            raise HTTPException(504, "পেজের তথ্য পড়তে সময়সীমা অতিক্রম করেছে।") from exc
        except Exception as exc:
            raise HTTPException(502, "পেজের তথ্য সংগ্রহ করা যায়নি।") from exc
        if not isinstance(page_data, dict):
            raise HTTPException(502, "পেজের তথ্যের কাঠামো সঠিক নয়।")
        links = [
            {"index": index, "text": item["text"] or item["url"], "url": item["url"]}
            for index, item in enumerate(page_data.get("links", []))
        ]
        self.last_used = time.monotonic()
        return {
            "session_id": self.id,
            "engine": "playwright_cdp",
            "url": self.page.url,
            "title": str(page_data.get("title", ""))[:500],
            "text": str(page_data.get("text", ""))[:MAX_PAGE_TEXT_LENGTH],
            "links": links,
            "fields": [
                item for item in page_data.get("fields", [])
                if isinstance(item, dict) and not is_sensitive_field(item)
            ][:30],
            "capabilities": interactive_browser_status()["capabilities"],
        }

    async def navigate(self, url: str) -> dict[str, Any]:
        safe_url = await asyncio.to_thread(validate_public_url, url)
        try:
            await self.page.goto(
                safe_url,
                wait_until="domcontentloaded",
                timeout=NAVIGATION_TIMEOUT_MS,
            )
        except PlaywrightTimeoutError as exc:
            raise HTTPException(504, "ওয়েবপেজ খুলতে সময়সীমা অতিক্রম করেছে।") from exc
        except Exception as exc:
            raise HTTPException(502, "ওয়েবপেজে নেভিগেশন ব্যর্থ হয়েছে।") from exc
        return await self.snapshot()


async def _expire_sessions_locked() -> None:
    now = time.monotonic()
    expired = [
        session_id
        for session_id, session in _sessions.items()
        if now - session.last_used > SESSION_TTL_SECONDS
    ]
    for session_id in expired:
        session = _sessions.pop(session_id)
        try:
            async with session.lock:
                await session.context.close()
        except Exception:
            pass


async def create_interactive_session(url: str) -> dict[str, Any]:
    if _native_cdp_enabled():
        return await _run_native_cdp("create", url)
    safe_url = await asyncio.to_thread(validate_public_url, url)
    status = interactive_browser_status()
    if not status["available"]:
        raise HTTPException(503, status["reason"] or "Interactive browser চালু নেই।")
    browser = await _get_browser()
    async with _sessions_lock:
        await _expire_sessions_locked()
        if len(_sessions) >= MAX_SESSIONS:
            raise HTTPException(429, "একসঙ্গে সর্বোচ্চ ৪টি interactive browser session চালানো যাবে।")
        context = None
        try:
            context = await browser.new_context(accept_downloads=False)
            page = await context.new_page()
            page.set_default_timeout(ACTION_TIMEOUT_MS)
            page.set_default_navigation_timeout(NAVIGATION_TIMEOUT_MS)
            await page.route("**/*", _guard_route)
        except Exception as exc:
            if context is not None:
                try:
                    await context.close()
                except Exception:
                    pass
            raise HTTPException(503, "নতুন browser context তৈরি করা যায়নি।") from exc
        session = InteractiveBrowserSession(uuid.uuid4().hex, context, page)
        _sessions[session.id] = session
    try:
        return await session.navigate(safe_url)
    except Exception:
        await close_interactive_session(session.id)
        raise


def _get_session(session_id: str) -> InteractiveBrowserSession:
    session = _sessions.get(session_id)
    if session is None:
        raise HTTPException(404, "Interactive browser session পাওয়া যায়নি বা মেয়াদ শেষ।")
    if time.monotonic() - session.last_used > SESSION_TTL_SECONDS:
        raise HTTPException(404, "Interactive browser session-এর মেয়াদ শেষ।")
    return session


async def click_interactive(
    session_id: str,
    selector: str | None = None,
    index: int | None = None,
    confirmed: bool = False,
) -> dict[str, Any]:
    if _native_cdp_enabled():
        return await _run_native_cdp("click", session_id, selector, index, confirmed)
    if (selector is None) == (index is None):
        raise HTTPException(400, "একটি CSS selector অথবা link index দিতে হবে।")
    session = _get_session(session_id)
    async with session.lock:
        if index is not None:
            current = await session.snapshot()
            if index < 0 or index >= len(current["links"]):
                raise HTTPException(404, "এই link index পাওয়া যায়নি।")
            return await session.navigate(current["links"][index]["url"])
        safe_selector = validate_selector(selector or "")
        locator = session.page.locator(safe_selector).first
        try:
            metadata = await locator.evaluate(
                """el => ({
                    tag: el.tagName,
                    type: el.getAttribute('type') || '',
                    role: el.getAttribute('role') || '',
                    text: (el.innerText || '').slice(0, 200),
                    aria_label: el.getAttribute('aria-label') || '',
                    value: el.value || '',
                    title: el.getAttribute('title') || '',
                    in_form: Boolean(el.closest('form'))
                })"""
            )
            if is_mutating_control(metadata) and not confirmed:
                raise HTTPException(409, "এই control form submit বা website-এ পরিবর্তন ঘটাতে পারে। চালাতে স্পষ্ট confirmation প্রয়োজন।")
            await locator.click(timeout=ACTION_TIMEOUT_MS)
        except HTTPException:
            raise
        except PlaywrightTimeoutError as exc:
            raise HTTPException(504, "Control-এ click করতে সময়সীমা অতিক্রম করেছে।") from exc
        except Exception as exc:
            raise HTTPException(400, "নির্বাচিত control-এ click করা যায়নি।") from exc
        session.last_used = time.monotonic()
        return await session.snapshot()


async def inspect_form_submit(session_id: str, selector: str) -> dict[str, Any]:
    if _native_cdp_enabled():
        return await _run_native_cdp("inspect", session_id, selector)
    """Describe a public form submit control without clicking or submitting it."""
    session = _get_session(session_id)
    safe_selector = validate_selector(selector)
    async with session.lock:
        locator = session.page.locator(safe_selector)
        try:
            if await locator.count() != 1:
                raise HTTPException(400, "Submit control selector অবশ্যই একটি control নির্দেশ করবে।")
            metadata = await locator.evaluate(
                """el => {
                    const form = el.form || el.closest('form');
                    const tag = el.tagName.toLowerCase();
                    const type = String(el.type || '').toLowerCase();
                    const formText = form ? (form.innerText || '').slice(0, 600) : '';
                    const controls = form ? Array.from(form.querySelectorAll('input,textarea,select'))
                        .slice(0, 40).map(field => ({
                            type: field.getAttribute('type') || '',
                            name: field.getAttribute('name') || '',
                            placeholder: field.getAttribute('placeholder') || '',
                            aria_label: field.getAttribute('aria-label') || '',
                            autocomplete: field.getAttribute('autocomplete') || '',
                            label: Array.from(field.labels || []).map(label => (label.innerText || '').trim()).join(' ')
                        })) : [];
                    return {
                        tag, type,
                        text: (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 180),
                        page_url: location.href,
                        action_url: form ? (el.hasAttribute('formaction') ? el.formAction : (form.action || location.href)) : '',
                        method: form ? String(el.hasAttribute('formmethod') ? el.formMethod : (form.method || 'get')).toUpperCase() : '',
                        target: form ? (el.hasAttribute('formtarget') ? el.formTarget : (form.target || '')) : '',
                        form_text: formText,
                        in_form: Boolean(form),
                        visible: (() => {
                            const style = window.getComputedStyle(el);
                            const rect = el.getBoundingClientRect();
                            return style.display !== 'none' && style.visibility !== 'hidden'
                                && rect.width > 0 && rect.height > 0;
                        })(),
                        disabled: Boolean(el.disabled || el.getAttribute('aria-disabled') === 'true'),
                        controls
                    };
                }"""
            )
            if not metadata.get("in_form") or metadata.get("type") != "submit":
                raise HTTPException(400, "শুধু HTML form-এর submit control অনুমোদিত।")
            if not metadata.get("visible") or metadata.get("disabled"):
                raise HTTPException(400, "Hidden বা disabled form submit control অনুমোদিত নয়।")
            if metadata.get("method") not in {"GET", "POST"}:
                raise HTTPException(400, "এই form method অনুমোদিত নয়।")
            if metadata.get("target") not in {"", "_self"}:
                raise HTTPException(400, "নতুন tab বা window খোলে এমন form submit অনুমোদিত নয়।")
            action_url = str(metadata.get("action_url", ""))
            validate_public_url(action_url)
            controls = metadata.get("controls", [])
            if any(
                isinstance(field, dict) and is_sensitive_field(field)
                for field in controls
            ):
                raise HTTPException(403, "Authentication বা payment field থাকা form submit করা যাবে না।")
            risk_text = " ".join(
                str(metadata.get(key, "")) for key in ("text", "form_text", "action_url")
            )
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
        except HTTPException:
            raise
        except PlaywrightTimeoutError as exc:
            raise HTTPException(504, "Form submit control পরীক্ষা করতে সময়সীমা অতিক্রম করেছে।") from exc
        except Exception as exc:
            raise HTTPException(400, "Form submit control যাচাই করা যায়নি।") from exc


async def submit_form_interactive(
    session_id: str,
    selector: str,
    confirmed: bool = False,
    expected_details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if _native_cdp_enabled():
        return await _run_native_cdp("submit", session_id, selector, confirmed, expected_details)
    """Submit only after approval for the exact form destination/method/control."""
    if not confirmed or not isinstance(expected_details, dict):
        raise HTTPException(409, "নির্দিষ্ট form destination ও method-এর ব্যবহারকারী অনুমোদন প্রয়োজন।")
    current_details = await inspect_form_submit(session_id, selector)
    for key in ("page_url", "action_url", "method", "submit_label"):
        if current_details.get(key) != expected_details.get(key):
            raise HTTPException(409, "Approval-এর পর form destination বা submit control বদলে গেছে; form submit করা হয়নি।")
    session = _get_session(session_id)
    safe_selector = validate_selector(selector)
    async with session.lock:
        try:
            await session.page.locator(safe_selector).click(timeout=ACTION_TIMEOUT_MS)
            try:
                await session.page.wait_for_load_state(
                    "domcontentloaded", timeout=8_000
                )
            except PlaywrightTimeoutError:
                pass
        except PlaywrightTimeoutError as exc:
            raise HTTPException(504, "Form submit control চালাতে সময়সীমা অতিক্রম করেছে।") from exc
        except Exception as exc:
            raise HTTPException(400, "Form submit করা যায়নি।") from exc
        session.last_used = time.monotonic()
        return await session.snapshot()


async def fill_interactive(
    session_id: str,
    selector: str,
    text: str,
    confirmed: bool = False,
) -> dict[str, Any]:
    if _native_cdp_enabled():
        return await _run_native_cdp("fill", session_id, selector, text, confirmed)
    safe_selector = validate_selector(selector)
    if len(text) > MAX_INPUT_LENGTH:
        raise HTTPException(413, "টাইপ করার লেখা ৪,০০০ অক্ষরের বেশি হতে পারবে না।")
    session = _get_session(session_id)
    async with session.lock:
        locator = session.page.locator(safe_selector).first
        try:
            metadata = await locator.evaluate(
                """el => ({
                    tag: el.tagName,
                    type: el.getAttribute('type') || '',
                    role: el.getAttribute('role') || '',
                    text: (el.innerText || '').slice(0, 200),
                    aria_label: el.getAttribute('aria-label') || '',
                    name: el.getAttribute('name') || '',
                    placeholder: el.getAttribute('placeholder') || '',
                    autocomplete: el.getAttribute('autocomplete') || '',
                    labels: Array.from(el.labels || []).map(label => (label.innerText || '').trim()).join(' '),
                    value: el.value || '',
                    title: el.getAttribute('title') || '',
                    in_form: Boolean(el.closest('form'))
                })"""
            )
            if is_sensitive_field(metadata) and not confirmed:
                raise HTTPException(409, "Authentication বা payment field-এ লেখা পাঠানো নিরাপত্তার কারণে বন্ধ।")
            await locator.fill(text, timeout=ACTION_TIMEOUT_MS)
        except HTTPException:
            raise
        except PlaywrightTimeoutError as exc:
            raise HTTPException(504, "Text field খুঁজে পেতে বা পূরণ করতে সময়সীমা অতিক্রম করেছে।") from exc
        except Exception as exc:
            raise HTTPException(400, "নির্বাচিত field পূরণ করা যায়নি।") from exc
        session.last_used = time.monotonic()
        return await session.snapshot()


async def scroll_interactive(session_id: str, delta_y: int) -> dict[str, Any]:
    if _native_cdp_enabled():
        return await _run_native_cdp("scroll", session_id, delta_y)
    if delta_y == 0 or abs(delta_y) > 5_000:
        raise HTTPException(400, "Scroll মান -৫,০০০ থেকে ৫,০০০ এর মধ্যে হতে হবে এবং শূন্য হতে পারবে না।")
    session = _get_session(session_id)
    async with session.lock:
        try:
            before_scroll = await session.page.evaluate("window.scrollY")
            await session.page.mouse.move(320, 240)
            await session.page.mouse.wheel(0, delta_y)
            try:
                await session.page.wait_for_function(
                    "(previous) => window.scrollY !== previous",
                    arg=before_scroll,
                    timeout=1_000,
                )
            except PlaywrightTimeoutError:
                # Some pages intercept wheel events or are already at a scroll boundary.
                pass
        except Exception as exc:
            raise HTTPException(400, "পেজ scroll করা যায়নি।") from exc
        session.last_used = time.monotonic()
        return await session.snapshot()


async def screenshot_interactive(session_id: str) -> dict[str, str]:
    if _native_cdp_enabled():
        return await _run_native_cdp("screenshot", session_id)
    session = _get_session(session_id)
    async with session.lock:
        try:
            image_bytes = await session.page.screenshot(type="png", full_page=False)
        except Exception as exc:
            raise HTTPException(502, "Browser screenshot নেওয়া যায়নি।") from exc
        if len(image_bytes) > MAX_SCREENSHOT_BYTES:
            raise HTTPException(413, "Screenshot ২ MB সীমা অতিক্রম করেছে।")
        session.last_used = time.monotonic()
        return {
            "session_id": session.id,
            "mime_type": "image/png",
            "base64": base64.b64encode(image_bytes).decode("ascii"),
        }


async def close_interactive_session(session_id: str) -> bool:
    if _native_cdp_enabled():
        return bool(await _run_native_cdp("close", session_id))
    async with _sessions_lock:
        session = _sessions.pop(session_id, None)
    if session is None:
        return False
    try:
        async with session.lock:
            await session.context.close()
    except Exception:
        pass
    return True


async def shutdown_interactive_browser() -> None:
    if _native_cdp_enabled():
        await _run_native_cdp("shutdown")
        return
    global _playwright_manager, _browser
    async with _sessions_lock:
        sessions = list(_sessions.values())
        _sessions.clear()
    for session in sessions:
        try:
            async with session.lock:
                await session.context.close()
        except Exception:
            pass
    async with _browser_lock:
        if _playwright_manager is not None:
            try:
                await _playwright_manager.stop()
            except Exception:
                pass
        _playwright_manager = None
        _browser = None
