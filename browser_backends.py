from __future__ import annotations

from typing import Any, Protocol

from fastapi import HTTPException

from browser_engine import close_session, get_session
from playwright_backend import (
    click_interactive,
    close_interactive_session,
    create_interactive_session,
    run_browser_coroutine,
    scroll_interactive,
)


class BrowserBackend(Protocol):
    """Small synchronous contract used by the autonomous Agent runtime."""

    engine_id: str
    supports_scroll: bool

    def open_page(self, url: str) -> dict[str, Any]: ...

    def click_link(self, session_id: str, index: int) -> dict[str, Any]: ...

    def scroll_page(self, session_id: str, delta_y: int) -> dict[str, Any]: ...

    def close_page(self, page: dict[str, Any]) -> None: ...


class LocalHTTPBrowserBackend:
    """SLN-owned low-resource HTTP/HTML/PDF/DOCX reader."""

    engine_id = "local"
    supports_scroll = False

    def open_page(self, url: str) -> dict[str, Any]:
        return get_session().open(url)

    def click_link(self, session_id: str, index: int) -> dict[str, Any]:
        return get_session(session_id).click(index)

    def scroll_page(self, session_id: str, delta_y: int) -> dict[str, Any]:
        raise HTTPException(400, "SLN Local HTTP browser scroll সমর্থন করে না।")

    def close_page(self, page: dict[str, Any]) -> None:
        # Keep Local HTTP sessions available to the Browser workspace.
        return None


class PlaywrightCDPBrowserBackend:
    """SLN-owned interactive browser connected to a trusted Chromium CDP endpoint."""

    engine_id = "playwright_cdp"
    supports_scroll = True

    def open_page(self, url: str) -> dict[str, Any]:
        return run_browser_coroutine(create_interactive_session(url), timeout=45)

    def click_link(self, session_id: str, index: int) -> dict[str, Any]:
        return run_browser_coroutine(
            click_interactive(session_id, index=index),
            timeout=30,
        )

    def scroll_page(self, session_id: str, delta_y: int) -> dict[str, Any]:
        return run_browser_coroutine(
            scroll_interactive(session_id, delta_y),
            timeout=30,
        )

    def close_page(self, page: dict[str, Any]) -> None:
        session_id = page.get("session_id")
        if not isinstance(session_id, str):
            return
        run_browser_coroutine(close_interactive_session(session_id), timeout=15)


def get_browser_backend(engine_id: str) -> BrowserBackend:
    """Resolve only SLN-owned engines; unknown values never fall back silently."""
    if engine_id == "local":
        return LocalHTTPBrowserBackend()
    if engine_id == "playwright_cdp":
        return PlaywrightCDPBrowserBackend()
    raise ValueError(f"Unsupported SLN browser engine: {engine_id}")
