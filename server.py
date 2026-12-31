from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Literal
from urllib.parse import quote_plus, urlsplit, urlunsplit
import xml.etree.ElementTree as ET
import re
import time
import threading
import uuid
import os
import secrets
from email.utils import parsedate_to_datetime

import requests
from bs4 import BeautifulSoup
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from browser_engine import close_session, get_session
from browser_backends import get_browser_backend
from agent_planner import build_agent_plan
from monitor_scheduler import monitor_scheduler_loop
import monitor_store
from dataset_builder import (
    build_dataset_result,
    build_dataset_task,
    dataset_to_csv,
    normalize_dataset_fields,
)
import dataset_store
from android_adb import (
    android_adb_status,
    disconnect_android_chrome,
    pair_and_connect_android_chrome,
)
from playwright_backend import (
    click_interactive,
    close_interactive_session,
    create_interactive_session,
    fill_interactive,
    interactive_browser_status,
    screenshot_interactive,
    scroll_interactive,
    shutdown_interactive_browser,
    run_browser_coroutine,
    stop_browser_loop,
)

APP_VERSION = "0.7.0-dev"

_AGENT_CANCEL_LOCK = threading.RLock()
_AGENT_CANCEL_EVENTS: dict[str, threading.Event] = {}
_AGENT_APPROVAL_EVENTS: dict[str, threading.Event] = {}
_AGENT_PENDING_ACTIONS: dict[str, dict[str, Any]] = {}
_AGENT_APPROVAL_DECISIONS: dict[str, bool | None] = {}
_AGENT_REJECTED_APPROVALS: set[str] = set()
AGENT_APPROVAL_TIMEOUT_SECONDS = 120
_MONITOR_SCHEDULER_TASK: asyncio.Task[None] | None = None


class AgentRunCancelled(Exception):
    """Internal cooperative-cancellation signal carrying the work completed so far."""

    def __init__(
        self,
        steps: list[dict[str, str]] | None = None,
        findings: list[dict[str, str]] | None = None,
        errors: list[str] | None = None,
    ) -> None:
        super().__init__("Agent run cancelled")
        self.steps = list(steps or [])
        self.findings = list(findings or [])
        self.errors = list(errors or [])


USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
)

app = FastAPI(
    title="SLN Browser API",
    description="A lightweight Bangla/English multi-source search starter.",
    version=APP_VERSION,
)

app.mount("/static", StaticFiles(directory="static"), name="static")

@app.middleware("http")
async def require_cloud_api_token(request: Request, call_next):
    """Fail closed for cloud-hosted API access until a scoped auth layer is installed.

    Local development remains unchanged. In cloud mode every /api route except
    the non-sensitive health probe requires a constant-time checked bearer token.
    """
    if os.getenv("SLN_CLOUD_MODE", "").strip().lower() in {"1", "true", "yes"}:
        if request.url.path.startswith("/api/") and request.url.path != "/api/health":
            configured_token = os.getenv("SLN_API_TOKEN", "")
            if len(configured_token) < 32:
                from fastapi.responses import JSONResponse
                return JSONResponse(
                    status_code=503,
                    content={"detail": "Cloud API authentication is not configured."},
                )
            authorization = request.headers.get("authorization", "")
            scheme, _, supplied_token = authorization.partition(" ")
            if scheme.lower() != "bearer" or not supplied_token or not secrets.compare_digest(supplied_token, configured_token):
                from fastapi.responses import JSONResponse
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Valid bearer token required."},
                    headers={"WWW-Authenticate": "Bearer"},
                )
    return await call_next(request)



class SearchRequest(BaseModel):
    q: str = Field(min_length=1, max_length=300)
    limit: int = Field(default=10, ge=1, le=20)


class MonitorCreateRequest(BaseModel):
    query: str = Field(min_length=3, max_length=300)
    interval_minutes: int = Field(default=60, ge=15, le=10080)


class MonitorStatusRequest(BaseModel):
    status: Literal["active", "paused"]


class DatasetCreateRequest(BaseModel):
    query: str = Field(min_length=3, max_length=250)
    fields: list[str] = Field(min_length=1, max_length=12)
    browser_engine: Literal["local", "playwright_cdp"] = "local"


@app.get("/")
def home() -> FileResponse:
    return FileResponse("static/index.html", headers={"Cache-Control": "no-store, no-cache, must-revalidate"})


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "app": "SLN Browser", "version": APP_VERSION}


def _parse_duckduckgo_html(html: str, limit: int) -> list[dict[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    page_text = soup.get_text(" ", strip=True).lower()
    if any(term in page_text for term in ("anomaly", "captcha", "automated")):
        return []

    results: list[dict[str, str]] = []
    # The full HTML and Lite layouts use slightly different wrappers.
    links = soup.select("a.result__a, a.result-link")
    for link in links:
        href = link.get("href", "").strip()
        title = link.get_text(" ", strip=True)
        if not href.startswith(("http://", "https://")) or not title:
            continue
        container = link.find_parent(class_="result") or link.find_parent("tr")
        snippet_node = (
            container.select_one(".result__snippet, .result-snippet")
            if container else None
        )
        if not snippet_node:
            # Lite sometimes places the snippet in the following table row.
            next_row = link.find_parent("tr")
            if next_row:
                next_row = next_row.find_next_sibling("tr")
                if next_row:
                    snippet_node = next_row.select_one(".result-snippet")
        results.append({
            "title": title,
            "url": href,
            "snippet": snippet_node.get_text(" ", strip=True) if snippet_node else "",
            "source": "DuckDuckGo",
        })
        if len(results) >= limit:
            break
    return results


def search_duckduckgo(query: str, limit: int) -> list[dict[str, str]]:
    """Try DuckDuckGo HTML, then its simpler Lite layout."""
    headers = {
        "User-Agent": USER_AGENT,
        "Accept-Language": "bn,en-US;q=0.9,en;q=0.8",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    endpoints = (
        "https://html.duckduckgo.com/html/",
        "https://lite.duckduckgo.com/lite/",
    )
    for endpoint in endpoints:
        response = requests.post(
            endpoint, data={"q": query, "kl": "wt-wt", "kp": "1"},
            headers=headers, timeout=12,
        )
        response.raise_for_status()
        results = _parse_duckduckgo_html(response.text, limit)
        if results:
            return results
    return []

def parse_published_date(value: str | None) -> str:
    if not value:
        return ""
    try:
        return parsedate_to_datetime(value).isoformat()
    except (TypeError, ValueError, OverflowError):
        return ""


def search_bing_rss(query: str, limit: int) -> list[dict[str, str]]:
    """Read Bing's public RSS search feed; availability and markup may change."""
    response = requests.get(
        "https://www.bing.com/search",
        params={"q": query, "format": "rss", "mkt": "en-US", "setlang": "en-US", "safeSearch": "Strict"},
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.8",
            "Accept-Language": "bn,en-US;q=0.9,en;q=0.8",
        },
        timeout=12,
    )
    response.raise_for_status()
    root = ET.fromstring(response.content)
    results: list[dict[str, str]] = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        url = (item.findtext("link") or "").strip()
        snippet = BeautifulSoup(
            item.findtext("description") or "", "html.parser"
        ).get_text(" ", strip=True)
        if title and url.startswith(("http://", "https://")):
            results.append({
                "title": title,
                "url": url,
                "snippet": snippet,
                "source": "Bing RSS",
                "published_at": parse_published_date(item.findtext("pubDate")),
            })
        if len(results) >= limit:
            break
    return results



def is_news_query(query: str) -> bool:
    q = query.lower()
    return any(term in q for term in (
        "আজকের খবর", "সর্বশেষ খবর", "সাম্প্রতিক খবর", "আজকের সংবাদ",
        "সর্বশেষ সংবাদ", "খবর", "সংবাদ", "latest news", "breaking news",
        "today news", "current news",
    ))


def search_google_news_rss(query: str, limit: int) -> list[dict[str, str]]:
    """Fetch matching headlines from Google News public RSS."""
    response = requests.get(
        "https://news.google.com/rss/search",
        params={"q": query, "hl": "bn", "gl": "BD", "ceid": "BD:bn", "safe": "active"},
        headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/xml"},
        timeout=12,
    )
    response.raise_for_status()
    root = ET.fromstring(response.content)
    results: list[dict[str, str]] = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        url = (item.findtext("link") or "").strip()
        snippet = BeautifulSoup(item.findtext("description") or "", "html.parser").get_text(" ", strip=True)
        if title and url.startswith(("http://", "https://")):
            results.append({"title": title, "url": url, "snippet": snippet, "source": "Google News RSS", "published_at": parse_published_date(item.findtext("pubDate"))})
        if len(results) >= limit:
            break
    return results


def search_wikipedia(query: str, limit: int) -> list[dict[str, str]]:
    """Last-resort topic search using Wikimedia's public MediaWiki API."""
    headers = {
        "User-Agent": "SLNBrowser/0.5.0 (personal learning project)",
        "Accept-Language": "bn,en;q=0.8",
    }
    last_error: Exception | None = None
    for language in ("bn", "en"):
        endpoint = f"https://{language}.wikipedia.org/w/api.php"
        params = {
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": limit,
            "format": "json",
            "utf8": 1,
        }
        try:
            response = requests.get(
                endpoint, params=params, headers=headers, timeout=12
            )
            response.raise_for_status()
            matches = response.json().get("query", {}).get("search", [])
            results = []
            for match in matches:
                page_title = match.get("title", "").strip()
                if not page_title:
                    continue
                results.append({
                    "title": page_title,
                    "url": (
                        f"https://{language}.wikipedia.org/wiki/"
                        f"{quote_plus(page_title.replace(' ', '_'))}"
                    ),
                    "snippet": BeautifulSoup(
                        match.get("snippet", ""), "html.parser"
                    ).get_text(" ", strip=True),
                    "source": f"Wikipedia ({language})",
                    "published_at": "",
                })
            if results:
                return results
        except (requests.RequestException, ValueError, ET.ParseError) as exc:
            last_error = exc
    if last_error:
        raise last_error
    return []


def normalize_url(url: str) -> str:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().removeprefix("www.")
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), host, path, "", ""))


def merge_results(
    groups: list[list[dict[str, str]]], limit: int
) -> list[dict[str, str]]:
    merged: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    for group in groups:
        for item in group:
            url_key = normalize_url(item["url"])
            title_key = re.sub(r"[^\w]+", "", item.get("title", "").lower())
            if url_key and url_key not in seen_urls and title_key not in seen_titles:
                seen_urls.add(url_key)
                if title_key:
                    seen_titles.add(title_key)
                merged.append(item)
            if len(merged) >= limit:
                return merged
    return merged


def _tokenize_words(value: str) -> list[str]:
    """Tokenize Latin and Bangla text without splitting Bengali vowel marks."""
    return [
        token.strip("_")
        for token in re.findall(r"[\w\u0980-\u09FF]+", value.lower(), flags=re.UNICODE)
        if token.strip("_")
    ]


def query_terms(query: str) -> list[str]:
    # Bengali vowel signs and other combining marks are not matched by \\w
    # alone. Include the full Bengali block so words such as "অর্থনৈতিক"
    # remain intact instead of becoming fragments.
    ignored = {
        "কি", "কেন", "কিভাবে", "কীভাবে", "কবে", "কোথায়", "কোথায়", "অবস্থা",
        "হবে", "হয়", "হয়", "পারবে", "পারে", "করবে", "করেছে",
        "নিয়ে", "নিয়ে", "এবং", "অথবা", "করো", "করুন", "দাও",
        "the", "is", "are", "was", "were", "a", "an", "and", "or",
        "of", "to", "in", "on", "for", "with", "how", "what", "when",
        "using", "research", "reliable", "sources", "source", "open",
        "extract", "important", "facts", "compare", "comparison",
        "information", "provide", "links", "report", "please",
    }
    return [
        token for token in _tokenize_words(query)
        if len(token) > 1 and token not in ignored
    ]

def _normalized_query_tokens(value: str) -> set[str]:
    """Normalize common Bangla inflections for lightweight relevance ranking."""
    tokens = query_terms(value)
    normalized: set[str] = set()
    suffixes = ("সমূহ", "গুলো", "গুলি", "টির", "এর", "ের", "তে", "টি", "টা")
    # Canonicalize common Bangla/English equivalents so Bengali queries can
    # match English-language search results without weakening relevance checks.
    aliases = {
        "বাংলাদেশ": "bangladesh", "অবস্থা": None, "situation": None,
        "india": "india", "ভারত": "india",
        "যুক্তরাষ্ট্র": "usa", "আমেরিকা": "usa", "usa": "usa",
        "অর্থনৈতিক": "economy", "অর্থনীতি": "economy",
        "economic": "economy", "economics": "economy", "economy": "economy",
        "মূল্যস্ফীতি": "inflation", "মুদ্রাস্ফীতি": "inflation",
        "inflation": "inflation",
        "জিডিপি": "gdp", "gdp": "gdp",
        "বেকারত্ব": "unemployment", "unemployment": "unemployment",
    }
    for token in tokens:
        base = token
        for suffix in suffixes:
            if token.endswith(suffix) and len(token) - len(suffix) >= 3:
                base = token[:-len(suffix)]
                break
        canonical = aliases.get(base, base)
        if canonical:
            normalized.add(canonical)
    return normalized


def filter_relevant_results(
    query: str, results: list[dict[str, str]]
) -> list[dict[str, str]]:
    """Remove explicit adult results and stably rank by title/snippet relevance."""
    terms = _normalized_query_tokens(query)
    adult_terms = (
        "porn", "xxx", "xvideos", "xnxx", "xhamster", "pornhub",
        "onlyfans", "sex video", "adult video", "nude", "nudes",
        "hentai", "erotic", "১৮+", "অশ্লীল", "পর্ন", "নগ্ন",
    )
    scored: list[tuple[int, int, dict[str, str]]] = []
    for position, item in enumerate(results):
        title = item.get("title", "").lower()
        snippet = item.get("snippet", "").lower()
        url = item.get("url", "").lower()
        combined = f"{title} {snippet} {url}"
        if any(term in combined for term in adult_terms):
            continue

        title_tokens = _normalized_query_tokens(title)
        snippet_tokens = _normalized_query_tokens(snippet)
        title_hits = len(terms & title_tokens)
        snippet_hits = len(terms & snippet_tokens)
        # A title match is stronger than a passing mention in page metadata.
        score = title_hits * 5 + snippet_hits
        scored.append((score, position, item))

    # Stable sort preserves provider order when relevance scores are equal.
    scored.sort(key=lambda row: (-row[0], row[1]))
    return [item for _, _, item in scored]


def agent_search_query(task: str) -> str:
    """Reduce natural-language instructions to topic terms for web search."""
    ignored = {
        "কয়টি", "কত", "কি", "কী", "কেন", "কিভাবে", "কীভাবে", "এবং",
        "অথবা", "বল", "বলো", "জানাও", "দাও", "হবে", "হয়", "হয়",
        "নিয়ে", "নিয়ে", "বর্তমান", "প্রতিটি", "সাইট", "সাইটের",
        "ওয়েবসাইট", "ওয়েবসাইটে", "অনুসন্ধান", "করো", "করুন", "পড়ো",
        "পড়", "পড়", "তথ্য", "গুরুত্বপূর্ণ", "তুলনা", "সূত্রসহ",
        "ফলাফল", "নির্ভরযোগ্য", "নির্ভরযোগ্যতা",
        "what", "which", "who", "when", "where", "why", "how", "many",
        "much", "tell", "list", "explain", "and", "the", "is", "using",
        "research", "reliable", "sources", "source", "open", "extract",
        "important", "facts", "compare", "comparison", "information",
        "provide", "links", "please",
    }
    tokens = []
    for token in _tokenize_words(task):
        if len(token) <= 1 or token in ignored or re.match(r"^[0-9০-৯]+", token):
            continue
        for suffix in ("সমূহ", "গুলো", "গুলি", "টির", "এর", "ের", "তে", "টি", "টা"):
            if token.endswith(suffix) and len(token) - len(suffix) >= 3:
                token = token[:-len(suffix)]
                break
        if token.translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")).isdigit():
            continue
        if token not in tokens:
            tokens.append(token)
    return " ".join(tokens) or task

def agent_search_result_is_relevant(query: str, title: str, snippet: str) -> bool:
    """Require meaningful topic coverage before spending a browser request."""
    terms = _normalized_query_tokens(query)
    ignored = {
        "কয়টি", "কত", "কি", "কী", "কেন", "কিভাবে", "কীভাবে",
        "এবং", "অথবা", "বল", "বলো", "জানাও", "দাও",
        "what", "which", "who", "when", "where", "why", "how", "many",
        "much", "tell", "list", "explain", "the", "is", "a", "an",
    }
    terms = {term for term in terms if term not in ignored and len(term) > 1}
    if not terms:
        return False
    title_hits = len(terms & _normalized_query_tokens(title))
    covered_terms = terms & (_normalized_query_tokens(title) | _normalized_query_tokens(snippet))
    # Avoid counting a single incidental keyword as a topical match.
    # Three-or-more-term topics need either two title hits, or one title hit
    # plus three distinct terms across title/snippet. Two-term topics need both.
    if len(terms) == 1:
        return title_hits == 1
    if len(terms) == 2:
        return title_hits >= 1 and len(covered_terms) == 2
    return title_hits >= 2 or (title_hits >= 1 and len(covered_terms) >= 3)


def agent_relevance_score(query: str, title: str, text: str) -> int:
    """Score topic overlap, giving page titles substantially more weight."""
    terms = _normalized_query_tokens(query)
    question_words = {
        "কয়টি", "কত", "কি", "কী", "কেন", "কিভাবে", "কীভাবে",
        "এবং", "অথবা", "বল", "বলো", "জানাও", "দাও",
        "what", "which", "who", "when", "where", "why", "how", "many",
        "much", "tell", "list", "explain",
    }
    terms = {term for term in terms if term not in question_words and len(term) > 1}
    if not terms:
        return 0
    title_terms = _normalized_query_tokens(title)
    text_terms = _normalized_query_tokens(text[:12000])
    title_hits = len(terms & title_terms)
    body_hits = len(terms & text_terms)
    return title_hits * 6 + min(body_hits, 12)


def agent_page_is_relevant(query: str, title: str, text: str) -> bool:
    """Reject pages that only mention query words incidentally."""
    terms = _normalized_query_tokens(query)
    question_words = {
        "কয়টি", "কত", "কি", "কী", "কেন", "কিভাবে", "কীভাবে",
        "এবং", "অথবা", "বল", "বলো", "জানাও", "দাও",
        "what", "which", "who", "when", "where", "why", "how", "many",
        "much", "tell", "list", "explain",
    }
    terms = {term for term in terms if term not in question_words and len(term) > 1}
    if not terms:
        return False
    title_hits = len(terms & _normalized_query_tokens(title))
    body_hits = len(terms & _normalized_query_tokens(text[:12000]))
    # Require a meaningful title match, or strong body coverage.
    # This intentionally prefers no source over a confidently wrong source.
    return title_hits >= 2 or (title_hits >= 1 and body_hits >= 2) or body_hits >= 5


FORM_SUBMISSION_INTENT_RE = re.compile(
    r"(?:"
    r"\b(?:submit|send|post)\s+(?:(?:the|this|that|a|an)\s+)?(?:form|application|message|request)\b"
    r"|\bsubmit\b.{0,40}\bform\b"
    r"|\bform\b.{0,24}\bsubmit\b"
    r"|(?:ফর্ম|ফরম).{0,30}(?:জমা|সাবমিট|পাঠাও|পাঠিয়ে|প্রেরণ)"
    r"|(?:জমা|সাবমিট).{0,20}(?:ফর্ম|ফরম)"
    r"|(?:জমা\s*(?:দাও|দিন|করো|করুন)|সাবমিট\s*(?:করো|করুন|দাও|দিন)|পাঠিয়ে\s*দাও|পাঠিয়ে\s*দিন|বার্তা\s*পাঠাও|প্রেরণ\s*করো)"
    r")",
    re.IGNORECASE,
)


def user_explicitly_requested_form_submission(task: str) -> bool:
    """Fail closed unless the user's task text explicitly asks to submit a form."""
    return bool(FORM_SUBMISSION_INTENT_RE.search(task or ""))


def agent_target_page_count(task: str, direct_url: bool = False) -> int:
    """Choose a bounded page budget from the task; explicit counts take priority."""
    if direct_url:
        return 1
    normalized = task.translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")).lower()
    match = re.search(r"(?:সর্বোচ্চ|কমপক্ষে|অন্তত|read|pages?|sources?)\s*(\d{1,2})|\b(\d{1,2})\s*(?:টি|টা|pages?|sources?)", normalized)
    if match:
        value = next((group for group in match.groups() if group), "5")
        return max(1, min(int(value), 12))
    research_terms = ("বিস্তারিত", "গবেষণা", "তুলনা", "বিশ্লেষণ", "গভীরভাবে", "comprehensive", "research", "compare", "comparison", "analyze", "analysis", "in-depth", "deep dive")
    return 8 if any(term in normalized for term in research_terms) else 5


def agent_run_status(findings_count: int, error_count: int, target_count: int = 5) -> str:
    """Only mark a run complete when it meets its requested evidence target."""
    if findings_count <= 0:
        return "failed"
    if findings_count >= target_count:
        return "completed"
    return "partial"


def make_summary(results: list[dict[str, str]]) -> str:
    """Create a transparent extractive overview; this is not AI-generated."""
    snippets = []
    for item in results:
        snippet = " ".join(item.get("snippet", "").split())
        if snippet and snippet not in snippets:
            snippets.append(snippet)
        if len(snippets) == 3:
            break
    return " ".join(snippets)


@app.post("/api/datasets", status_code=202)
def create_dataset(
    payload: DatasetCreateRequest,
    request: Request,
    background_tasks: BackgroundTasks,
) -> dict[str, str]:
    require_loopback_browser_client(request)
    try:
        fields = normalize_dataset_fields(payload.fields)
        task = build_dataset_task(payload.query, fields)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    try:
        job = dataset_store.create_dataset_job(payload.query.strip(), fields)
    except ValueError as exc:
        raise HTTPException(429, str(exc)) from exc
    agent_run_id: str | None = None
    try:
        agent_payload = AgentPlanRequest(task=task, browser_engine=payload.browser_engine)
        agent_run_id = create_run(task, payload.browser_engine)
        if not dataset_store.attach_agent_run(job["id"], agent_run_id):
            raise RuntimeError("Dataset job could not be attached to its Agent run.")
        cancel_event = threading.Event()
        with _AGENT_CANCEL_LOCK:
            _AGENT_CANCEL_EVENTS[agent_run_id] = cancel_event
            _AGENT_APPROVAL_EVENTS[agent_run_id] = threading.Event()
            _AGENT_APPROVAL_DECISIONS[agent_run_id] = None
            _AGENT_REJECTED_APPROVALS.discard(agent_run_id)
        background_tasks.add_task(
            _execute_dataset_background,
            job["id"],
            agent_run_id,
            agent_payload,
            cancel_event,
            payload.query.strip(),
            fields,
        )
    except Exception as exc:
        if agent_run_id:
            finish_run(
                agent_run_id,
                "failed",
                {"status": "failed", "findings": [], "steps": [], "error": type(exc).__name__},
            )
            with _AGENT_CANCEL_LOCK:
                _AGENT_CANCEL_EVENTS.pop(agent_run_id, None)
                _AGENT_APPROVAL_EVENTS.pop(agent_run_id, None)
                _AGENT_APPROVAL_DECISIONS.pop(agent_run_id, None)
                _AGENT_REJECTED_APPROVALS.discard(agent_run_id)
        dataset_store.finish_dataset_job(
            job["id"],
            "failed",
            {"status": "failed", "fields": fields, "rows": [], "row_count": 0,
             "note": "Dataset job শুরু করা যায়নি।", "error": type(exc).__name__},
        )
        raise HTTPException(500, "Dataset job শুরু করা যায়নি।") from exc
    return {"dataset_id": job["id"], "agent_run_id": agent_run_id or "", "status": "running"}


@app.get("/api/datasets")
def list_datasets(request: Request, limit: int = 20) -> dict[str, Any]:
    require_loopback_browser_client(request)
    jobs = dataset_store.list_dataset_jobs(limit)
    return {
        "datasets": [
            {
                "id": item["id"],
                "query": item["query"],
                "fields": item["fields"],
                "agent_run_id": item["agent_run_id"],
                "status": item["status"],
                "created_at": item["created_at"],
                "updated_at": item["updated_at"],
                "row_count": item["row_count"],
            }
            for item in jobs
        ]
    }


@app.get("/api/datasets/{dataset_id}")
def get_dataset(dataset_id: str, request: Request) -> dict[str, Any]:
    require_loopback_browser_client(request)
    job = dataset_store.read_dataset_job(dataset_id)
    if job is None:
        raise HTTPException(404, "এই Dataset job পাওয়া যায়নি।")
    return job


@app.post("/api/datasets/{dataset_id}/cancel")
def cancel_dataset(dataset_id: str, request: Request) -> dict[str, str]:
    require_loopback_browser_client(request)
    job = dataset_store.read_dataset_job(dataset_id)
    if job is None:
        raise HTTPException(404, "এই Dataset job পাওয়া যায়নি।")
    if job["status"] != "running" or not job["agent_run_id"]:
        raise HTTPException(409, "এই Dataset job আর চলমান নেই।")
    agent_cancel(job["agent_run_id"])
    return {"dataset_id": dataset_id, "status": "cancelling"}


@app.get("/api/datasets/{dataset_id}/export.csv")
def export_dataset(dataset_id: str, request: Request) -> Response:
    require_loopback_browser_client(request)
    job = dataset_store.read_dataset_job(dataset_id)
    if job is None:
        raise HTTPException(404, "এই Dataset job পাওয়া যায়নি।")
    if job["status"] not in {"completed", "partial", "cancelled"} or not job["row_count"]:
        raise HTTPException(409, "Dataset-এ export করার মতো সম্পন্ন row নেই।")
    csv_content = dataset_to_csv(job["result"])
    return Response(
        content=csv_content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="sln-dataset-{dataset_id[:8]}.csv"'},
    )


@app.delete("/api/datasets/{dataset_id}")
def delete_dataset(dataset_id: str, request: Request) -> dict[str, bool]:
    require_loopback_browser_client(request)
    job = dataset_store.read_dataset_job(dataset_id)
    if job is None:
        raise HTTPException(404, "এই Dataset job পাওয়া যায়নি।")
    if job["status"] == "running":
        raise HTTPException(409, "চলমান Dataset আগে Cancel করুন।")
    if not dataset_store.delete_dataset_job(dataset_id):
        raise HTTPException(409, "Dataset job মুছে ফেলা যায়নি।")
    return {"deleted": True}


@app.post("/api/monitors", status_code=201)
def create_web_monitor(
    payload: MonitorCreateRequest,
    request: Request,
) -> dict[str, Any]:
    require_loopback_browser_client(request)
    try:
        return monitor_store.create_monitor(payload.query, payload.interval_minutes)
    except ValueError as exc:
        raise HTTPException(429, str(exc)) from exc


@app.get("/api/monitors")
def list_web_monitors(request: Request, limit: int = 20) -> dict[str, Any]:
    require_loopback_browser_client(request)
    return {"monitors": monitor_store.list_monitors(limit)}


@app.get("/api/monitors/{monitor_id}")
def get_web_monitor(monitor_id: str, request: Request) -> dict[str, Any]:
    require_loopback_browser_client(request)
    monitor = monitor_store.read_monitor(monitor_id)
    if monitor is None:
        raise HTTPException(404, "এই Monitor পাওয়া যায়নি।")
    return monitor


@app.patch("/api/monitors/{monitor_id}")
def update_web_monitor(
    monitor_id: str,
    payload: MonitorStatusRequest,
    request: Request,
) -> dict[str, Any]:
    require_loopback_browser_client(request)
    monitor = monitor_store.set_monitor_status(monitor_id, payload.status)
    if monitor is None:
        raise HTTPException(404, "এই Monitor পাওয়া যায়নি।")
    return monitor


@app.delete("/api/monitors/{monitor_id}")
def delete_web_monitor(monitor_id: str, request: Request) -> dict[str, bool]:
    require_loopback_browser_client(request)
    if not monitor_store.delete_monitor(monitor_id):
        raise HTTPException(404, "এই Monitor পাওয়া যায়নি।")
    return {"deleted": True}


def _search_for_monitor(query: str, limit: int) -> dict[str, Any]:
    return search(SearchRequest(q=query, limit=limit))


@app.post("/api/search")
def search(payload: SearchRequest) -> dict[str, Any]:
    query = payload.q.strip()
    if not query:
        raise HTTPException(status_code=400, detail="Search query cannot be empty.")

    provider_errors: list[str] = []
    groups: list[list[dict[str, str]]] = []

    # Query general web providers together. For ordinary topic searches,
    # also query Wikipedia as a supplementary source, not only as a fallback.
    news_mode = is_news_query(query)
    provider_groups: dict[str, list[dict[str, str]]] = {}
    with ThreadPoolExecutor(max_workers=4 if news_mode else 3) as executor:
        futures = {
            executor.submit(search_duckduckgo, query, 20): "DuckDuckGo",
            executor.submit(search_bing_rss, query, 20): "Bing RSS",
        }
        if news_mode:
            futures[executor.submit(search_google_news_rss, query, 20)] = "Google News RSS"
        else:
            futures[executor.submit(search_wikipedia, query, 10)] = "Wikipedia"

        for future in as_completed(futures):
            source_name = futures[future]
            try:
                found = future.result()
                if found:
                    provider_groups[source_name] = found
            except (requests.RequestException, ValueError, ET.ParseError) as exc:
                provider_errors.append(f"{source_name}: {type(exc).__name__}")

    # Stable source priority keeps the main web results first, then adds
    # supplementary encyclopedia results without waiting for an empty page.
    ordered_groups = [
        provider_groups[name]
        for name in ("Bing RSS", "DuckDuckGo", "Google News RSS", "Wikipedia")
        if name in provider_groups
    ]
    provider_counts = {name: len(items) for name, items in provider_groups.items()}
    merged_results = merge_results(ordered_groups, 40)
    merged_count = len(merged_results)
    results = filter_relevant_results(query, merged_results)
    filtered_count = len(results)
    if results:
        results = results[:payload.limit]
        sources = list(dict.fromkeys(item["source"] for item in results))
        provider = " + ".join(sources)
    else:
        provider = "none"

    if not results:
        detail = (
            "এই মুহূর্তে DuckDuckGo, Bing ও Wikipedia থেকে ফলাফল পাওয়া যায়নি। "
            "ইন্টারনেট সংযোগ পরীক্ষা করে আবার চেষ্টা করুন।"
        )
        raise HTTPException(status_code=503, detail=detail)

    return {
        "query": query,
        "total_results": len(results),
        "search_mode": "news" if news_mode else "web",
        "provider": provider,
        "summary": make_summary(results),
        "results": results,
        "sources_used": list(dict.fromkeys(item["source"] for item in results)),
        "search_diagnostics": {
            "provider_counts": provider_counts,
            "merged_before_relevance": merged_count,
            "after_general_relevance": filtered_count,
        },
    }


class BrowserNavigateRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


class BrowserClickRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=64)
    index: int = Field(ge=0, le=99)


class BrowserFormRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=64)
    index: int = Field(ge=0, le=29)
    fields: dict[str, str] = Field(default_factory=dict)
    confirmed: bool = False


class AgentApprovalRequest(BaseModel):
    request_id: str = Field(min_length=32, max_length=32)
    decision: Literal["approve", "reject"]


class AgentPlanRequest(BaseModel):
    task: str = Field(min_length=3, max_length=1000)
    browser_engine: Literal["local", "playwright_cdp"] = "local"


class InteractiveBrowserNavigateRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


class InteractiveBrowserSessionRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=64)


class InteractiveBrowserClickRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=64)
    selector: str | None = Field(default=None, max_length=512)
    index: int | None = Field(default=None, ge=0, le=59)
    confirmed: bool = False


class InteractiveBrowserFillRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=64)
    selector: str = Field(min_length=1, max_length=512)
    text: str = Field(max_length=4000)
    confirmed: bool = False


class InteractiveBrowserScrollRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=64)
    delta_y: int = Field(ge=-5000, le=5000)


class AndroidAdbPairRequest(BaseModel):
    host: str = Field(min_length=7, max_length=15)
    pairing_port: int = Field(ge=1, le=65535)
    pairing_code: str
    connect_port: int = Field(ge=1, le=65535)


def require_loopback_browser_client(request: Request) -> None:
    """Require a direct loopback client and reject cross-origin browser requests."""
    client_host = request.client.host if request.client else ""
    forwarded = request.headers.get("x-forwarded-for") or request.headers.get("forwarded")
    if client_host not in {"127.0.0.1", "::1"} or forwarded:
        raise HTTPException(403, "নিরাপত্তার কারণে interactive browser control শুধু সরাসরি localhost থেকে ব্যবহার করা যাবে।")

    origin = request.headers.get("origin", "").strip()
    if origin:
        parts = urlsplit(origin)
        host_header = request.headers.get("host", "").strip().lower()
        if (
            parts.scheme not in {"http", "https"}
            or (parts.hostname or "").lower() not in {"127.0.0.1", "::1", "localhost"}
            or not parts.netloc
            or parts.netloc.lower() != host_header
            or parts.username
            or parts.password
            or parts.path not in {"", "/"}
            or parts.query
            or parts.fragment
        ):
            raise HTTPException(403, "Cross-origin browser control request নিরাপত্তার কারণে বন্ধ।")

    fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
    if fetch_site and fetch_site not in {"same-origin", "none"}:
        raise HTTPException(403, "Cross-site browser control request নিরাপত্তার কারণে বন্ধ।")


@app.get("/api/browser/capabilities")
def browser_capabilities() -> dict[str, Any]:
    interactive = interactive_browser_status()
    return {
        "default_engine": "http",
        "engines": [
            {
                "id": "http",
                "name": "SLN Local HTTP",
                "available": True,
                "capabilities": ["navigate", "click_link", "read_html", "read_pdf", "read_docx", "basic_html_forms"],
                "limitations": ["javascript", "type", "scroll", "screenshot", "javascript_only_controls"],
            },
            interactive,
        ],
    }


@app.get("/api/browser/android-adb/status")
def browser_android_adb_status(request: Request) -> dict[str, Any]:
    require_loopback_browser_client(request)
    return android_adb_status()


@app.post("/api/browser/android-adb/connect")
def browser_android_adb_connect(
    payload: AndroidAdbPairRequest,
    request: Request,
) -> dict[str, Any]:
    require_loopback_browser_client(request)
    result = pair_and_connect_android_chrome(
        payload.host,
        payload.pairing_port,
        payload.pairing_code,
        payload.connect_port,
    )
    result["interactive_engine"] = interactive_browser_status()
    return result


@app.post("/api/browser/android-adb/disconnect")
def browser_android_adb_disconnect(request: Request) -> dict[str, Any]:
    require_loopback_browser_client(request)
    try:
        run_browser_coroutine(shutdown_interactive_browser(), timeout=20)
    finally:
        stop_browser_loop()
    return disconnect_android_chrome()


@app.post("/api/browser/interactive/navigate")
def browser_interactive_navigate(
    payload: InteractiveBrowserNavigateRequest,
    request: Request,
) -> dict[str, Any]:
    require_loopback_browser_client(request)
    return run_browser_coroutine(create_interactive_session(payload.url), timeout=45)


@app.post("/api/browser/interactive/click")
def browser_interactive_click(
    payload: InteractiveBrowserClickRequest,
    request: Request,
) -> dict[str, Any]:
    require_loopback_browser_client(request)
    return run_browser_coroutine(
        click_interactive(
            payload.session_id,
            selector=payload.selector,
            index=payload.index,
            confirmed=payload.confirmed,
        ),
        timeout=30,
    )


@app.post("/api/browser/interactive/type")
def browser_interactive_type(
    payload: InteractiveBrowserFillRequest,
    request: Request,
) -> dict[str, Any]:
    require_loopback_browser_client(request)
    return run_browser_coroutine(
        fill_interactive(
            payload.session_id,
            payload.selector,
            payload.text,
            confirmed=payload.confirmed,
        ),
        timeout=30,
    )


@app.post("/api/browser/interactive/scroll")
def browser_interactive_scroll(
    payload: InteractiveBrowserScrollRequest,
    request: Request,
) -> dict[str, Any]:
    require_loopback_browser_client(request)
    return run_browser_coroutine(
        scroll_interactive(payload.session_id, payload.delta_y),
        timeout=30,
    )


@app.post("/api/browser/interactive/screenshot")
def browser_interactive_screenshot(
    payload: InteractiveBrowserSessionRequest,
    request: Request,
) -> dict[str, str]:
    require_loopback_browser_client(request)
    return run_browser_coroutine(screenshot_interactive(payload.session_id), timeout=30)


@app.delete("/api/browser/interactive/session/{session_id}")
def browser_interactive_close_session(session_id: str, request: Request) -> dict[str, Any]:
    require_loopback_browser_client(request)
    if not run_browser_coroutine(close_interactive_session(session_id), timeout=15):
        raise HTTPException(404, "Interactive browser session পাওয়া যায়নি।")
    return {"closed": True, "session_id": session_id}


@app.on_event("startup")
def recover_interrupted_agent_runs() -> None:
    """Recover Agent runs first, then reconcile dependent Dataset jobs."""
    recover_interrupted_runs()
    recover_interrupted_dataset_jobs()


@app.on_event("startup")
async def start_monitor_scheduler() -> None:
    """Start one low-resource scheduler for durable read-only web monitors."""
    global _MONITOR_SCHEDULER_TASK
    await asyncio.to_thread(monitor_store.list_monitors, 1)
    if _MONITOR_SCHEDULER_TASK is None or _MONITOR_SCHEDULER_TASK.done():
        _MONITOR_SCHEDULER_TASK = asyncio.create_task(
            monitor_scheduler_loop(_search_for_monitor, poll_interval_seconds=15),
            name="sln-read-only-monitor-scheduler",
        )


@app.on_event("shutdown")
async def stop_monitor_scheduler() -> None:
    """Stop the scheduler cleanly before the application shuts down."""
    global _MONITOR_SCHEDULER_TASK
    task = _MONITOR_SCHEDULER_TASK
    _MONITOR_SCHEDULER_TASK = None
    if task is not None:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


@app.on_event("shutdown")
def shutdown_browser_backends() -> None:
    try:
        run_browser_coroutine(shutdown_interactive_browser(), timeout=15)
    finally:
        stop_browser_loop()


@app.post("/api/browser/navigate")
def browser_navigate(payload: BrowserNavigateRequest) -> dict[str, Any]:
    """Open a public HTML page using SLN's own lightweight HTTP browser."""
    session = get_session()
    return session.open(payload.url)


@app.post("/api/browser/click")
def browser_click(payload: BrowserClickRequest) -> dict[str, Any]:
    return get_session(payload.session_id).click(payload.index)


@app.post("/api/browser/submit-form")
def browser_submit_form(
    payload: BrowserFormRequest,
    request: Request,
) -> dict[str, Any]:
    require_loopback_browser_client(request)
    if not payload.confirmed:
        raise HTTPException(
            409,
            "Form জমা দেওয়ার আগে স্পষ্ট confirmation দিতে হবে।",
        )
    return get_session(payload.session_id).submit_form(
        payload.index,
        payload.fields,
        confirmed=True,
    )


@app.delete("/api/browser/session/{session_id}")
def browser_close_session(session_id: str) -> dict[str, Any]:
    if not close_session(session_id):
        raise HTTPException(status_code=404, detail="এই Browser session পাওয়া যায়নি।")
    return {"closed": True, "session_id": session_id}


@app.post("/api/agent/plan")
def agent_plan(payload: AgentPlanRequest) -> dict[str, Any]:
    """Return a transparent, bounded rule-based plan; no LLM is implied."""
    return build_agent_plan(payload.task)


def agent_needs_source_recovery(candidates: list[dict[str, str]], target_pages: int) -> bool:
    """Retry search when primary results cover fewer than four useful domains."""
    hosts = {
        (urlsplit(item.get("url", "")).hostname or "").lower().removeprefix("www.")
        for item in candidates if item.get("url")
    }
    return len(hosts) < min(target_pages, 4)


def is_retryable_agent_read_error(error: Exception) -> bool:
    """Retry only transient read failures; never repeat client, policy or rate-limit errors."""
    if isinstance(error, HTTPException):
        return error.status_code in {502, 503, 504}
    return isinstance(error, (requests.Timeout, requests.ConnectionError))


def select_agent_candidates(
    candidates: list[dict[str, str]],
    search_query: str,
    target_pages: int,
    is_direct_url: bool = False,
) -> tuple[list[dict[str, str]], dict[str, int]]:
    """Choose bounded, unique HTTP(S) URLs and report why candidates were skipped."""
    budget = 1 if is_direct_url else min(12, max(target_pages * 2, target_pages))
    query_is_english = bool(re.search(r"[a-z]", search_query.lower()))
    selected: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    host_counts: dict[str, int] = {}
    stats = {
        "budget": budget,
        "invalid": 0,
        "duplicate": 0,
        "bangla_wikipedia": 0,
        "domain_limit": 0,
    }

    # Prefer independent publishers and primary sources before encyclopedia
    # mirrors. Wikipedia remains eligible as a fallback, but should not crowd
    # out every other domain when relevance scores are tied.
    def _is_wikipedia(item: dict[str, str]) -> bool:
        try:
            host = (urlsplit((item.get("url") or "").strip()).hostname or "").lower()
        except ValueError:
            return False
        return host.removeprefix("www.").endswith("wikipedia.org")

    ordered_candidates = (
        [item for item in candidates if not _is_wikipedia(item)]
        + [item for item in candidates if _is_wikipedia(item)]
    )
    for item in ordered_candidates:
        url = (item.get("url") or "").strip()
        try:
            parts = urlsplit(url)
            host = (parts.hostname or "").lower().removeprefix("www.")
            url_key = normalize_url(url)
        except ValueError:
            stats["invalid"] += 1
            continue
        if parts.scheme.lower() not in {"http", "https"} or not host or not url_key:
            stats["invalid"] += 1
            continue
        if url_key in seen_urls:
            stats["duplicate"] += 1
            continue
        if query_is_english and host == "bn.wikipedia.org":
            stats["bangla_wikipedia"] += 1
            continue
        host_limit = 1 if host.endswith("wikipedia.org") else 2
        if host_counts.get(host, 0) >= host_limit:
            stats["domain_limit"] += 1
            continue

        seen_urls.add(url_key)
        host_counts[host] = host_counts.get(host, 0) + 1
        selected.append(item)
        if len(selected) >= budget:
            break
    return selected, stats


class _ProgressStepList(list[dict[str, str]]):
    """List-compatible step collector that persists snapshots as work advances."""

    def __init__(self, on_change: Any = None) -> None:
        super().__init__()
        self._on_change = on_change

    def append(self, step: dict[str, str]) -> None:
        super().append(step)
        if self._on_change is not None:
            self._on_change(list(self))


def _agent_run_execute(
    payload: AgentPlanRequest,
    run_id: str | None = None,
    cancel_event: threading.Event | None = None,
    resume_findings: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Run a task, persist live steps when requested, and release browser sessions."""
    if payload.browser_engine == "playwright_cdp":
        status = interactive_browser_status()
        if not status["available"]:
            raise HTTPException(503, status["reason"] or "SLN Interactive browser চালু নেই।")
    browser_backend = get_browser_backend(payload.browser_engine)
    agent_sessions: list[str] = []
    try:
        def progress_callback(steps: list[dict[str, str]]) -> None:
            if not run_id:
                return
            with _AGENT_CANCEL_LOCK:
                pending = _AGENT_PENDING_ACTIONS.get(run_id)
                pending_snapshot = dict(pending) if pending else None
            # A transient history-store issue must not abort bounded browser reads; approval requests fail closed separately.
            try:
                update_run_progress(run_id, steps, pending_snapshot)
            except Exception:
                pass

        def checkpoint_callback(
            steps: list[dict[str, str]],
            findings: list[dict[str, str]],
        ) -> None:
            if not run_id:
                return
            with _AGENT_CANCEL_LOCK:
                pending = _AGENT_PENDING_ACTIONS.get(run_id)
                pending_snapshot = dict(pending) if pending else None
            try:
                update_run_progress(run_id, steps, pending_snapshot, findings)
            except Exception:
                # Search/read work continues if the optional history store is temporarily unavailable.
                pass

        progress_hook = progress_callback if run_id else None
        checkpoint_hook = checkpoint_callback if run_id else None
        with _AGENT_CANCEL_LOCK:
            approval_enabled = bool(run_id and run_id in _AGENT_APPROVAL_EVENTS)
        try:
            return _agent_run_execute_inner(
                payload, agent_sessions, browser_backend, progress_hook,
                cancel_event, resume_findings, approval_enabled, run_id,
                checkpoint_hook,
            )
        except AgentRunCancelled as exc:
            cancelled_steps = exc.steps + [{
                "action": "cancel", "status": "completed",
                "detail": "ব্যবহারকারীর অনুরোধে Agent কাজ বন্ধ করা হয়েছে।",
            }]
            if progress_hook is not None:
                progress_hook(cancelled_steps)
            return {
                "task": payload.task.strip(),
                "browser_engine": payload.browser_engine,
                "planner": "SLN Agent",
                "status": "cancelled",
                "steps": cancelled_steps,
                "findings": exc.findings,
                "errors": exc.errors,
                "note": "Agent কাজটি নিরাপদ সীমায় থামানো হয়েছে। ইতিমধ্যে পাওয়া ফলাফল রাখা হয়েছে; চলমান HTTP/CDP request শেষ বা timeout হওয়া পর্যন্ত বাতিল সম্পূর্ণ হতে কিছু সময় লাগতে পারে।",
            }
    finally:
        for session_id in dict.fromkeys(agent_sessions):
            try:
                browser_backend.close_session(session_id)
            except Exception:
                pass


def _agent_run_execute_inner(
    payload: AgentPlanRequest,
    agent_sessions: list[str],
    browser_backend: Any,
    progress_callback: Any = None,
    cancel_event: threading.Event | None = None,
    resume_findings: list[dict[str, str]] | None = None,
    approval_enabled: bool = False,
    run_id: str | None = None,
    checkpoint_callback: Any = None,
) -> dict[str, Any]:
    """Run a bounded task; any form submission pauses for explicit user approval."""
    task = payload.task.strip()

    def open_agent_page(url: str) -> dict[str, Any]:
        page = browser_backend.open_page(url)
        session_id = page.get("session_id")
        if isinstance(session_id, str):
            agent_sessions.append(session_id)
        return page

    def click_agent_link(session_id: str, index: int) -> dict[str, Any]:
        if session_id not in agent_sessions:
            raise HTTPException(403, "এই Agent run-এর তৈরি নয় এমন browser session ব্যবহার করা যাবে না।")
        return browser_backend.click_link(session_id, index)

    def close_agent_page(page: dict[str, Any]) -> None:
        session_id = page.get("session_id")
        if not isinstance(session_id, str):
            return
        try:
            browser_backend.close_session(session_id)
        except Exception:
            pass
        try:
            agent_sessions.remove(session_id)
        except ValueError:
            pass

    def scroll_agent_page(session_id: str, delta_y: int) -> dict[str, Any]:
        if session_id not in agent_sessions:
            raise HTTPException(403, "এই Agent run-এর তৈরি নয় এমন browser session ব্যবহার করা যাবে না।")
        return browser_backend.scroll_page(session_id, delta_y)

    def fill_agent_field(
        session_id: str, selector: str, text_to_fill: str
    ) -> dict[str, Any]:
        if payload.browser_engine != "playwright_cdp":
            raise HTTPException(400, "SLN Local arbitrary field typing সমর্থন করে না।")
        if session_id not in agent_sessions:
            raise HTTPException(403, "এই Agent run-এর তৈরি নয় এমন browser session ব্যবহার করা যাবে না।")
        return browser_backend.fill_field(session_id, selector, text_to_fill)

    def request_agent_form_submit(
        session_id: str, selector: str
    ) -> dict[str, Any]:
        check_cancelled()
        if not user_explicitly_requested_form_submission(task):
            return {
                "approved": False,
                "reason": "The user's task did not explicitly request form submission; no approval prompt was created.",
            }
        if not run_id:
            return {"approved": False, "reason": "Background approval is unavailable."}
        with _AGENT_CANCEL_LOCK:
            if run_id in _AGENT_REJECTED_APPROVALS:
                return {"approved": False, "reason": "User rejected form submission; do not ask again."}
        if payload.browser_engine != "playwright_cdp" or session_id not in agent_sessions:
            raise HTTPException(403, "শুধু এই run-এর Interactive browser session অনুমোদিত।")
        details = browser_backend.inspect_form_submit(session_id, selector)
        with _AGENT_CANCEL_LOCK:
            approval_event = _AGENT_APPROVAL_EVENTS.get(run_id)
            if approval_event is None:
                return {"approved": False, "reason": "Approval control is unavailable."}
            if run_id in _AGENT_PENDING_ACTIONS:
                raise HTTPException(409, "আগের form approval request এখনো অপেক্ষমাণ।")
            request_id = uuid.uuid4().hex
            pending = {
                "request_id": request_id,
                "page_url": details["page_url"],
                "action_url": details["action_url"],
                "method": details["method"],
                "submit_label": details["submit_label"],
                "form_summary": details["form_summary"],
            }
            _AGENT_PENDING_ACTIONS[run_id] = pending
            _AGENT_APPROVAL_DECISIONS[run_id] = None
            approval_event.clear()
        steps.append({
            "action": "approval_required",
            "status": "running",
            "detail": "Form submit করার আগে ব্যবহারকারীর অনুমোদনের জন্য অপেক্ষা করছে",
        })
        try:
            update_run_progress(run_id, list(steps), pending)
        except Exception:
            with _AGENT_CANCEL_LOCK:
                _AGENT_PENDING_ACTIONS.pop(run_id, None)
                _AGENT_APPROVAL_DECISIONS.pop(run_id, None)
            progress_callback(list(steps))
            return {"approved": False, "reason": "Approval request সংরক্ষণ করা যায়নি; form submit করা হয়নি।"}

        deadline = time.monotonic() + AGENT_APPROVAL_TIMEOUT_SECONDS
        while not approval_event.wait(0.25):
            check_cancelled()
            if time.monotonic() >= deadline:
                break
        check_cancelled()
        with _AGENT_CANCEL_LOCK:
            decision = _AGENT_APPROVAL_DECISIONS.pop(run_id, None)
            _AGENT_PENDING_ACTIONS.pop(run_id, None)
        if decision is not True:
            with _AGENT_CANCEL_LOCK:
                _AGENT_REJECTED_APPROVALS.add(run_id)
            steps.append({
                "action": "approval_rejected",
                "status": "skipped",
                "detail": "Form submit অনুমোদিত হয়নি বা অনুমোদনের সময়সীমা শেষ হয়েছে",
            })
            progress_callback(list(steps))
            return {"approved": False, "reason": "User rejected or approval timed out."}
        check_cancelled()
        page = browser_backend.submit_form(
            session_id, selector, confirmed=True, expected_details=details
        )
        steps.append({
            "action": "form_submitted",
            "status": "completed",
            "detail": f"{details['method']} form user approval-এর পর submit করা হয়েছে",
        })
        progress_callback(list(steps))
        return {"approved": True, "page": page}

    url_match = re.search(r"https?://[^\s]+", task)
    is_direct_url = bool(url_match)
    search_query = agent_search_query(task)
    target_pages = agent_target_page_count(task, is_direct_url)
    steps = _ProgressStepList(progress_callback)
    findings: list[dict[str, str]] = [
        {
            "title": str(item.get("title", ""))[:300],
            "url": str(item.get("url", ""))[:1000],
            "source": str(item.get("source", "Previous run"))[:120],
            "snippet": str(item.get("snippet", ""))[:1800],
            "document_type": str(item.get("document_type", "html"))[:20],
        }
        for item in (resume_findings or [])
        if isinstance(item, dict)
        and isinstance(item.get("url"), str)
        and item.get("url", "").startswith(("http://", "https://"))
    ]
    errors: list[str] = []
    if findings:
        steps.append({
            "action": "resume_checkpoint", "status": "completed",
            "detail": f"আগের run থেকে {len(findings)}টি সম্পন্ন উৎস পুনরুদ্ধার করা হয়েছে",
        })
        if checkpoint_callback is not None:
            checkpoint_callback(list(steps), list(findings))

    def check_cancelled() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise AgentRunCancelled(steps, findings, errors)

    check_cancelled()

    def sync_hybrid_progress(hybrid_steps: list[dict[str, str]]) -> None:
        steps[:] = hybrid_steps
        if progress_callback is not None:
            progress_callback(list(steps))

    def sync_hybrid_checkpoint(
        hybrid_steps: list[dict[str, str]],
        hybrid_findings: list[dict[str, str]],
    ) -> None:
        steps[:] = hybrid_steps
        findings[:] = [
            dict(item) for item in hybrid_findings if isinstance(item, dict)
        ]
        if checkpoint_callback is not None:
            checkpoint_callback(list(steps), list(findings))

    # Optional model-directed planning; deterministic workflow remains fallback.
    from agent_hybrid import run_hybrid_agent, hybrid_ai_enabled
    if hybrid_ai_enabled() and not findings:
        def hybrid_search(query: str, limit: int) -> list[dict[str, Any]]:
            return search(SearchRequest(q=query, limit=min(5, max(1, limit))))["results"]

        def hybrid_open(url: str) -> dict[str, Any]:
            return open_agent_page(url)

        hybrid_result = run_hybrid_agent(
            task,
            hybrid_search,
            hybrid_open,
            click_fn=click_agent_link,
            scroll_fn=scroll_agent_page if payload.browser_engine == "playwright_cdp" else None,
            fill_fn=fill_agent_field if payload.browser_engine == "playwright_cdp" else None,
            form_submit_fn=(
                request_agent_form_submit
                if (
                    payload.browser_engine == "playwright_cdp"
                    and approval_enabled
                    and user_explicitly_requested_form_submission(task)
                )
                else None
            ),
            cancel_check=check_cancelled,
            progress_callback=sync_hybrid_progress,
            checkpoint_callback=sync_hybrid_checkpoint,
        )
        check_cancelled()
        if hybrid_result is None and payload.browser_engine == "playwright_cdp":
            for session_id in dict.fromkeys(agent_sessions):
                try:
                    browser_backend.close_session(session_id)
                except Exception:
                    pass
            agent_sessions.clear()
        if hybrid_result:
            hybrid_steps = [
                {"action": "hybrid_planning", "status": "completed",
                 "detail": "AI পরিস্থিতি অনুযায়ী সার্চ ও পেজ পড়ার পরবর্তী পদক্ষেপ নির্বাচন করেছে; Rule-Based safety limits কার্যকর।"}
            ] + hybrid_result["steps"]
            if progress_callback is not None:
                progress_callback(hybrid_steps)
            return {
                "task": task,
                "browser_engine": payload.browser_engine,
                "planner": hybrid_result["planner"],
                "status": agent_run_status(len(hybrid_result["findings"]), 0, max(1, len(hybrid_result["findings"]))),
                "steps": hybrid_steps,
                "findings": hybrid_result["findings"],
                "answer": hybrid_result["answer"],
                "structured_comparison": hybrid_result.get("structured_comparison"),
                "agent_mode": hybrid_result["agent_mode"],
                "limits": hybrid_result["limits"],
                "errors": [],
                "note": "Hybrid AI Planner bounded Search ও Browser tools ব্যবহার করেছে। কোনো form submit-এর আগে আলাদা user approval বাধ্যতামূলক; login/payment/high-risk form block করা হয়। API/tool failure হলে বিদ্যমান Rule-Based workflow fallback হিসেবে থাকে।"
            }

    check_cancelled()
    if url_match:
        candidates = [{"title": "Requested webpage", "url": url_match.group(0).rstrip(".,)"), "snippet": "", "source": "Direct URL"}]
        steps.append({"action": "navigate", "status": "completed", "detail": "নির্দেশিত URL খোলা হচ্ছে"})
    else:
        steps.append({"action": "search", "status": "running", "detail": "SLN-এর বিদ্যমান Search Engine দিয়ে উৎস খোঁজা"})
        try:
            search_data = search(SearchRequest(q=search_query, limit=20))
            candidates = search_data["results"]
            search_diagnostics = search_data.get("search_diagnostics", {})
            # Rank and discard candidates with no meaningful title/snippet overlap.
            ranked_candidates = []
            for position, candidate in enumerate(candidates):
                score = agent_relevance_score(
                    search_query, candidate.get("title", ""),
                    candidate.get("snippet", ""),
                )
                ranked_candidates.append((score, position, candidate))
            ranked_candidates.sort(key=lambda row: (-row[0], row[1]))
            # Never open unrelated fallback results just to fill the page budget.
            # A source must show at least one topic-token match in its title/snippet.
            positive_candidates = [
                row for row in ranked_candidates
                if agent_search_result_is_relevant(
                    search_query, row[2].get("title", ""), row[2].get("snippet", "")
                )
            ]
            candidates = [row[2] for row in positive_candidates[:20]]
            provider_counts = search_diagnostics.get("provider_counts", {})
            provider_summary = ", ".join(
                f"{name}: {count}" for name, count in sorted(provider_counts.items())
            ) or "provider breakdown unavailable"
            steps.append({
                "action": "search", "status": "completed",
                "detail": (
                    f'{len(search_data["results"])}টি ফলাফল পাওয়া গেছে; '
                    f'Agent relevance pass={len(positive_candidates)}, '
                    f'reject={len(search_data["results"]) - len(positive_candidates)}; '
                    f'provider: {provider_summary}; '
                    f'general relevance-এর আগে merged={search_diagnostics.get("merged_before_relevance", "n/a")}, '
                    f'পরে={search_diagnostics.get("after_general_relevance", "n/a")}; '
                    f'সর্বোচ্চ {min(12, max(target_pages * 2, target_pages))}টি উৎস বিবেচনা; '
                    f'লক্ষ্য {target_pages}টি প্রাসঙ্গিক পেজ'
                )
            })
        except HTTPException as exc:
            raise HTTPException(status_code=503, detail=f"সার্চ থেকে উৎস পাওয়া যায়নি: {exc.detail}")

    # If primary results are concentrated on too few domains, make at most
    # two focused recovery searches. Never bypass a site's access controls.
    check_cancelled()
    if not is_direct_url:
        primary_hosts = {
            (urlsplit(item.get("url", "")).hostname or "").lower().removeprefix("www.")
            for item in candidates if item.get("url")
        }
        if agent_needs_source_recovery(candidates, target_pages):
            recovery_queries = [
                f'"{search_query}" definition',
                f'"{search_query}" methodology',
            ]
            for recovery_query in recovery_queries:
                check_cancelled()
                try:
                    recovery_data = search(SearchRequest(q=recovery_query, limit=20))
                    existing = {normalize_url(item.get("url", "")) for item in candidates}
                    added = [
                        item for item in recovery_data["results"]
                        if normalize_url(item.get("url", "")) not in existing
                        and agent_search_result_is_relevant(
                            search_query, item.get("title", ""), item.get("snippet", "")
                        )
                    ]
                    candidates.extend(added)
                    steps.append({
                        "action": "search_retry", "status": "completed" if added else "skipped",
                        "detail": f'বিকল্প সার্চে {len(added)}টি নতুন প্রাসঙ্গিক উৎস পাওয়া গেছে: {recovery_query}',
                    })
                    primary_hosts.update(
                        (urlsplit(item.get("url", "")).hostname or "").lower().removeprefix("www.")
                        for item in added if item.get("url")
                    )
                    if len(primary_hosts) >= min(target_pages, 4):
                        break
                except HTTPException as exc:
                    steps.append({"action": "search_retry", "status": "failed", "detail": str(exc.detail)})

    query_is_english = bool(re.search(r"[a-z]", search_query.lower()))
    # Select browser candidates separately so every rejection is observable.
    unique_candidates, selection_stats = select_agent_candidates(
        candidates, search_query, target_pages, is_direct_url
    )
    resumed_urls = {
        normalize_url(item.get("url", ""))
        for item in findings if item.get("url")
    }
    if resumed_urls:
        unique_candidates = [
            item for item in unique_candidates
            if normalize_url(item.get("url", "")) not in resumed_urls
        ]
    if len(findings) >= target_pages:
        unique_candidates = []
    steps.append({
        "action": "select_candidates",
        "status": "completed" if unique_candidates else "failed",
        "detail": (
            f'{len(candidates)}টি সার্চ ফলাফল পরীক্ষা; '
            f'{len(unique_candidates)}টি URL Browser-এর জন্য নির্বাচিত; '
            f'বাদ: invalid={selection_stats["invalid"]}, duplicate={selection_stats["duplicate"]}, '
            f'বাংলা-Wikipedia={selection_stats["bangla_wikipedia"]}, '
            f'domain-limit={selection_stats["domain_limit"]}; '
            f'সীমা {selection_stats["budget"]}'
        ),
    })
    if not unique_candidates:
        errors.append(
            "Candidate selection produced zero browser URLs "
            f"(checked={len(candidates)}, stats={selection_stats})"
        )

    # Read candidates in small waves. Stop as soon as the requested number
    # of relevant pages is collected, rather than opening every search result.

    def read_candidate(item: dict[str, str]) -> dict[str, Any]:
        original_url = item["url"]
        parts = urlsplit(original_url)
        variants = [original_url]
        if parts.hostname and parts.hostname.endswith(".m.wikipedia.org"):
            desktop_host = parts.hostname.replace(".m.wikipedia.org", ".wikipedia.org")
            variants.append(urlunsplit((parts.scheme, desktop_host, parts.path, parts.query, "")))
        last_error: Exception | None = None
        retries = 0
        for candidate_url in dict.fromkeys(variants):
            for attempt in range(2):
                page: dict[str, Any] | None = None
                try:
                    page = open_agent_page(candidate_url)
                    text = " ".join(page.get("text", "").split())
                    page_title = page.get("title") or item.get("title", "Untitled")
                    page_relevant = agent_page_is_relevant(search_query, page_title, text)
                    result_relevant = agent_page_is_relevant(
                        search_query, item.get("title", ""), item.get("snippet", "")
                    )
                    if not is_direct_url and not (page_relevant or result_relevant):
                        return {
                            "kind": "skipped", "url": original_url,
                            "title": page_title, "retries": retries,
                        }
                    return {
                        "kind": "completed", "item": item, "page": page,
                        "text": text, "title": page_title, "url": original_url,
                        "retries": retries,
                    }
                except (HTTPException, requests.RequestException, ValueError) as exc:
                    last_error = exc
                    if attempt == 0 and retries == 0 and is_retryable_agent_read_error(exc):
                        retries += 1
                        time.sleep(0.25)
                        continue
                    break
                finally:
                    if page is not None:
                        close_agent_page(page)
        if isinstance(last_error, HTTPException):
            reason = str(last_error.detail)
        elif last_error is not None:
            status_code = getattr(getattr(last_error, "response", None), "status_code", None)
            reason = f"HTTP {status_code}" if status_code else type(last_error).__name__
        else:
            reason = "UnknownError"
        return {
            "kind": "failed", "url": original_url, "reason": reason,
            "retries": retries,
        }

    # Preserve search ranking while allowing up to three independent reads at once.
    for batch_start in range(0, len(unique_candidates), 3):
        check_cancelled()
        batch = unique_candidates[batch_start:batch_start + 3]
        batch_results: dict[int, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=3) as executor:
            futures = {
                executor.submit(read_candidate, item): batch_start + offset
                for offset, item in enumerate(batch)
            }
            for future in as_completed(futures):
                index = futures[future]
                try:
                    batch_results[index] = future.result()
                except Exception as exc:
                    batch_results[index] = {
                        "kind": "failed",
                        "url": unique_candidates[index].get("url", ""),
                        "reason": type(exc).__name__,
                    }

        for index in sorted(batch_results):
            result = batch_results[index]
            if result.get("retries"):
                steps.append({
                    "action": "read_retry", "status": "completed",
                    "detail": f'{result["url"]}: সাময়িক ত্রুটির পর {result["retries"]} বার পুনরায় চেষ্টা করা হয়েছে',
                })
            if result["kind"] == "failed":
                errors.append(f'{result["url"]}: {result["reason"]}')
                steps.append({"action": "extract", "status": "failed", "detail": f'{result["url"]}: {result["reason"]}'})
            elif result["kind"] == "skipped":
                detail = result.get("reason") or f'বিষয়ের সঙ্গে যথেষ্ট মিল নেই, উৎস বাদ: {result["title"]}'
                steps.append({"action": "extract", "status": "skipped", "detail": detail})
            else:
                item = result["item"]
                page = result["page"]
                findings.append({
                    "title": result["title"],
                    "url": page.get("url", result["url"]),
                    "source": item.get("source", "Direct URL"),
                    "snippet": result["text"][:1800] or item.get("snippet", ""),
                    "document_type": page.get("document_type", "html"),
                })
                steps.append({"action": "extract", "status": "completed", "detail": f'পড়া হয়েছে: {result["title"]}'})
                if checkpoint_callback is not None:
                    checkpoint_callback(list(steps), list(findings))
                if len(findings) >= target_pages:
                    break
        if len(findings) >= target_pages:
            break

    # Recover after real extraction failures, not only when initial domains are few.
    # Search at most twice, then read only unseen candidates within the remaining budget.
    if not is_direct_url and len(findings) < target_pages:
        retry_queries = [
            f'"{search_query}" definition',
            f'"{search_query}" methodology',
        ]
        attempted_urls = {
            normalize_url(item.get("url", "")) for item in unique_candidates
        } | resumed_urls
        attempted_hosts = {
            (urlsplit(item.get("url", "")).hostname or "").lower().removeprefix("www.")
            for item in unique_candidates if item.get("url")
        }
        for retry_query in retry_queries:
            check_cancelled()
            if len(findings) >= target_pages:
                break
            try:
                retry_data = search(SearchRequest(q=retry_query, limit=20))
                retry_items = []
                for candidate in retry_data["results"]:
                    candidate_url = candidate.get("url", "")
                    candidate_key = normalize_url(candidate_url)
                    candidate_host = (urlsplit(candidate_url).hostname or "").lower().removeprefix("www.")
                    if (not candidate_key or candidate_key in attempted_urls or not candidate_host
                            or not agent_search_result_is_relevant(
                                search_query, candidate.get("title", ""), candidate.get("snippet", "")
                            )):
                        continue
                    if bool(re.search(r"[a-z]", search_query.lower())) and candidate_host == "bn.wikipedia.org":
                        continue
                    if candidate_host.endswith("wikipedia.org") and candidate_host in attempted_hosts:
                        continue
                    retry_items.append(candidate)
                    attempted_urls.add(candidate_key)
                    attempted_hosts.add(candidate_host)
                steps.append({
                    "action": "search_retry",
                    "status": "completed" if retry_items else "skipped",
                    "detail": f"পরবর্তী extraction recovery: {len(retry_items)}টি নতুন প্রাসঙ্গিক উৎস পাওয়া গেছে ({retry_query})",
                })
                for item in retry_items:
                    check_cancelled()
                    if len(findings) >= target_pages:
                        break
                    result = read_candidate(item)
                    if result.get("retries"):
                        steps.append({
                            "action": "read_retry", "status": "completed",
                            "detail": f'{result["url"]}: সাময়িক ত্রুটির পর {result["retries"]} বার পুনরায় চেষ্টা করা হয়েছে',
                        })
                    if result["kind"] == "failed":
                        errors.append(f'{result["url"]}: {result["reason"]}')
                        steps.append({"action": "extract", "status": "failed", "detail": f'{result["url"]}: {result["reason"]}'})
                    elif result["kind"] == "skipped":
                        steps.append({"action": "extract", "status": "skipped", "detail": f'বিষয়ের সঙ্গে যথেষ্ট মিল নেই, উৎস বাদ: {result["title"]}'})
                    else:
                        page = result["page"]
                        findings.append({
                            "title": result["title"],
                            "url": page.get("url", result["url"]),
                            "source": item.get("source", "Search"),
                            "snippet": result["text"][:1800] or item.get("snippet", ""),
                            "document_type": page.get("document_type", "html"),
                        })
                        steps.append({"action": "extract", "status": "completed", "detail": f'পড়া হয়েছে: {result["title"]}'})
                        if checkpoint_callback is not None:
                            checkpoint_callback(list(steps), list(findings))
            except HTTPException as exc:
                steps.append({"action": "search_retry", "status": "failed", "detail": str(exc.detail)})

    # Optional model synthesis: keep the deterministic browser workflow as fallback.
    check_cancelled()
    from agent_ai import synthesize_findings
    ai_answer = synthesize_findings(task, findings)
    check_cancelled()
    agent_mode = "openai_agents_sdk" if ai_answer else "rule_based_fallback"

    if not findings:
        return {
            "task": task, "browser_engine": payload.browser_engine,
            "planner": "SLN Rule Agent v0.2", "status": agent_run_status(0, len(errors), target_pages),
            "steps": steps, "findings": [], "errors": errors,
            "note": (
                "সার্চে পাওয়া ফলাফলের শিরোনাম/সারাংশে কাজের বিষয়ের সঙ্গে মিল পাওয়া যায়নি; "
                "তাই সম্পর্কহীন পেজ খোলা হয়নি।"
                if not candidates else
                (
                    "প্রাসঙ্গিক মনে হওয়া কোনো ওয়েবপেজ পড়া যায়নি। SLN Interactive browser দিয়ে JavaScript-rendered পেজ পড়ার চেষ্টা করা হয়েছে।"
                    if payload.browser_engine == "playwright_cdp" else
                    "প্রাসঙ্গিক মনে হওয়া কোনো ওয়েবপেজ পড়া যায়নি। SLN Local HTTP browser JavaScript চালায় না।"
                )
            )
        }

    return {
        "task": task,
        "browser_engine": payload.browser_engine,
        "planner": "SLN Rule Agent v0.2",
        "status": agent_run_status(len(findings), len(errors), target_pages),
        "steps": steps,
        "findings": findings,
        "answer": ai_answer or "",
        "agent_mode": agent_mode,
        "errors": errors,
        "note": (
            f"SLN Search ও {'SLN Interactive (Playwright/CDP)' if payload.browser_engine == 'playwright_cdp' else 'SLN Local HTTP'} Browser দিয়ে {len(findings)}টি প্রাসঙ্গিক পাবলিক পেজ পড়েছে। "
            f"অতিরিক্ত উৎসে {len(errors)}টি ত্রুটি হয়েছে। "
            + ("OpenAI API দিয়ে উৎসভিত্তিক উত্তর তৈরি হয়েছে।" if ai_answer else
               "OpenAI API অনুপলভ্য; নিয়মভিত্তিক ফলাফল দেখানো হয়েছে।")
            + " কোনো লগইন বা ওয়েবসাইট পরিবর্তনকারী কাজ করা হয়নি।"
        )
    }


# Persistent Agent run history (SQLite; standard library only).
from agent_store import create_run, finish_run, list_runs, read_run, recover_interrupted_runs, update_run_progress


def _execute_agent_background(
    run_id: str,
    payload: AgentPlanRequest,
    cancel_event: threading.Event,
    resume_findings: list[dict[str, str]] | None = None,
) -> None:
    """Execute a queued Agent run and persist its terminal result."""
    try:
        try:
            result = _agent_run_execute(
                payload, run_id=run_id, cancel_event=cancel_event,
                resume_findings=resume_findings,
            )
        except HTTPException as exc:
            finish_run(run_id, "failed", {
                "task": payload.task.strip(),
                "browser_engine": payload.browser_engine,
                "steps": [],
                "findings": [],
                "error": str(exc.detail),
            })
        except Exception as exc:
            finish_run(run_id, "failed", {
                "task": payload.task.strip(),
                "browser_engine": payload.browser_engine,
                "steps": [],
                "findings": [],
                "error": type(exc).__name__,
            })
        else:
            finish_run(run_id, result.get("status", "failed"), result)
    finally:
        with _AGENT_CANCEL_LOCK:
            _AGENT_CANCEL_EVENTS.pop(run_id, None)
            _AGENT_APPROVAL_EVENTS.pop(run_id, None)
            _AGENT_PENDING_ACTIONS.pop(run_id, None)
            _AGENT_APPROVAL_DECISIONS.pop(run_id, None)
            _AGENT_REJECTED_APPROVALS.discard(run_id)


def _execute_dataset_background(
    dataset_id: str,
    agent_run_id: str,
    payload: AgentPlanRequest,
    cancel_event: threading.Event,
    query: str,
    fields: list[str],
) -> None:
    """Run the existing bounded Agent, then persist its evidence-validated dataset."""
    try:
        _execute_agent_background(agent_run_id, payload, cancel_event)
        record = read_run(agent_run_id)
        if record is None:
            raise RuntimeError("Agent run record was not found.")
        agent_result = record.get("result") or {}
        dataset = build_dataset_result(agent_result, fields, query)
        dataset["agent_run_id"] = agent_run_id
        agent_status = record.get("status")
        if agent_status == "cancelled":
            status = "cancelled"
        elif agent_status == "failed":
            status = "partial" if dataset["rows"] else "failed"
        else:
            status = dataset["status"]
        dataset_store.finish_dataset_job(dataset_id, status, dataset)
    except Exception as exc:
        dataset_store.finish_dataset_job(
            dataset_id,
            "failed",
            {
                "status": "failed", "fields": fields, "rows": [], "row_count": 0,
                "note": "Dataset তৈরি করা যায়নি।", "error": type(exc).__name__,
                "agent_run_id": agent_run_id,
            },
        )


def recover_interrupted_dataset_jobs() -> int:
    """Reconcile Dataset jobs against Agent run records after a process restart."""
    recovered = 0
    for job in dataset_store.list_active_dataset_jobs():
        record = read_run(job.get("agent_run_id", "")) if job.get("agent_run_id") else None
        if record is None:
            dataset_store.finish_dataset_job(
                job["id"], "failed",
                {"status": "failed", "fields": job["fields"], "rows": [], "row_count": 0,
                 "note": "Agent run record পাওয়া যায়নি; Dataset job পুনরুদ্ধার করা যায়নি।"},
            )
            recovered += 1
            continue
        if record.get("status") == "running":
            continue
        try:
            dataset = build_dataset_result(record.get("result") or {}, job["fields"], job["query"])
            dataset["agent_run_id"] = job["agent_run_id"]
            agent_status = record.get("status")
            if agent_status == "cancelled":
                status = "cancelled"
            elif agent_status == "failed":
                status = "partial" if dataset["rows"] else "failed"
            else:
                status = dataset["status"]
            dataset_store.finish_dataset_job(job["id"], status, dataset)
        except Exception as exc:
            dataset_store.finish_dataset_job(
                job["id"], "failed",
                {"status": "failed", "fields": job["fields"], "rows": [], "row_count": 0,
                 "note": "Restart-এর পর Dataset job পুনরুদ্ধার করা যায়নি।",
                 "error": type(exc).__name__},
            )
        recovered += 1
    return recovered


@app.post("/api/agent/start", status_code=202)
def agent_start(
    payload: AgentPlanRequest,
    request: Request,
    background_tasks: BackgroundTasks,
) -> dict[str, str]:
    """Start an Agent run asynchronously; poll its history record for live steps."""
    if payload.browser_engine == "playwright_cdp":
        require_loopback_browser_client(request)
    run_id = create_run(payload.task.strip(), payload.browser_engine)
    cancel_event = threading.Event()
    with _AGENT_CANCEL_LOCK:
        _AGENT_CANCEL_EVENTS[run_id] = cancel_event
        _AGENT_APPROVAL_EVENTS[run_id] = threading.Event()
        _AGENT_APPROVAL_DECISIONS[run_id] = None
        _AGENT_REJECTED_APPROVALS.discard(run_id)
    background_tasks.add_task(
        _execute_agent_background, run_id, payload, cancel_event
    )
    return {"run_id": run_id, "status": "running"}


@app.post("/api/agent/history/{run_id}/resume", status_code=202)
def agent_resume(
    run_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
) -> dict[str, str]:
    """Create a new run from the safe findings checkpoint of an incomplete run."""
    previous = read_run(run_id)
    if previous is None:
        raise HTTPException(404, "এই Agent run পাওয়া যায়নি।")
    if previous["status"] not in {"cancelled", "partial", "failed"}:
        raise HTTPException(409, "শুধু অসম্পূর্ণ, ব্যর্থ বা বাতিল run পুনরায় চালানো যাবে।")
    previous_result = previous.get("result") or {}
    engine = previous_result.get("browser_engine", "local")
    if engine not in {"local", "playwright_cdp"}:
        engine = "local"
    if engine == "playwright_cdp":
        require_loopback_browser_client(request)
    previous_findings = previous_result.get("findings", [])
    if not isinstance(previous_findings, list):
        previous_findings = []
    payload = AgentPlanRequest(
        task=previous["task"],
        browser_engine=engine,
    )
    new_run_id = create_run(payload.task.strip(), engine)
    cancel_event = threading.Event()
    with _AGENT_CANCEL_LOCK:
        _AGENT_CANCEL_EVENTS[new_run_id] = cancel_event
        _AGENT_APPROVAL_EVENTS[new_run_id] = threading.Event()
        _AGENT_APPROVAL_DECISIONS[new_run_id] = None
        _AGENT_REJECTED_APPROVALS.discard(new_run_id)
    background_tasks.add_task(
        _execute_agent_background,
        new_run_id,
        payload,
        cancel_event,
        previous_findings,
    )
    return {
        "run_id": new_run_id,
        "status": "running",
        "resumed_from": run_id,
    }


@app.post("/api/agent/history/{run_id}/cancel")
def agent_cancel(run_id: str) -> dict[str, str]:
    """Request cooperative cancellation of an active background Agent run."""
    record = read_run(run_id)
    if record is None:
        raise HTTPException(404, "এই Agent run পাওয়া যায়নি।")
    if record["status"] != "running":
        raise HTTPException(409, "এই Agent run আর চলমান নেই।")
    with _AGENT_CANCEL_LOCK:
        cancel_event = _AGENT_CANCEL_EVENTS.get(run_id)
        if cancel_event is None:
            raise HTTPException(409, "এই run-এর cancellation control পাওয়া যাচ্ছে না।")
        cancel_event.set()
    return {"run_id": run_id, "status": "cancelling"}


@app.post("/api/agent/history/{run_id}/approval")
def agent_approval(
    run_id: str,
    payload: AgentApprovalRequest,
    request: Request,
) -> dict[str, str]:
    """Approve or reject the exact pending form action for one active run."""
    require_loopback_browser_client(request)
    record = read_run(run_id)
    if record is None:
        raise HTTPException(404, "এই Agent run পাওয়া যায়নি।")
    if record["status"] != "running":
        raise HTTPException(409, "এই Agent run আর চলমান নেই।")
    with _AGENT_CANCEL_LOCK:
        pending = _AGENT_PENDING_ACTIONS.get(run_id)
        approval_event = _AGENT_APPROVAL_EVENTS.get(run_id)
        cancel_event = _AGENT_CANCEL_EVENTS.get(run_id)
        if pending is None or approval_event is None:
            raise HTTPException(409, "কোনো form approval এখন অপেক্ষমাণ নেই।")
        if pending.get("request_id") != payload.request_id:
            raise HTTPException(409, "এই approval request আর সক্রিয় নেই।")
        if cancel_event is None or cancel_event.is_set():
            raise HTTPException(409, "Agent run বাতিল হচ্ছে; form submit করা যাবে না।")
        if _AGENT_APPROVAL_DECISIONS.get(run_id) is not None:
            raise HTTPException(409, "এই approval request-এর সিদ্ধান্ত ইতিমধ্যে দেওয়া হয়েছে।")
        approved = payload.decision == "approve"
        _AGENT_APPROVAL_DECISIONS[run_id] = approved
        approval_event.set()
    return {
        "run_id": run_id,
        "request_id": payload.request_id,
        "status": "approved" if approved else "rejected",
    }


@app.post("/api/agent/run")
def agent_run(payload: AgentPlanRequest, request: Request) -> dict[str, Any]:
    if payload.browser_engine == "playwright_cdp":
        require_loopback_browser_client(request)
    run_id = create_run(payload.task.strip(), payload.browser_engine)
    try:
        result = _agent_run_execute(payload, run_id=run_id)
    except HTTPException as exc:
        finish_run(run_id, "failed", {
            "task": payload.task.strip(),
            "browser_engine": payload.browser_engine,
            "steps": [],
            "findings": [],
            "error": str(exc.detail),
        })
        raise
    except Exception as exc:
        finish_run(run_id, "failed", {
            "task": payload.task.strip(),
            "browser_engine": payload.browser_engine,
            "steps": [],
            "findings": [],
            "error": type(exc).__name__,
        })
        raise HTTPException(status_code=500, detail="Agent কাজটি সম্পন্ন করতে পারেনি।") from exc
    finish_run(run_id, result.get("status", "failed"), result)
    return {**result, "run_id": run_id}


@app.get("/api/agent/history")
def agent_history(limit: int = 20) -> dict[str, Any]:
    safe_limit = max(1, min(limit, 50))
    return {"runs": list_runs(safe_limit)}


@app.get("/api/agent/history/{run_id}")
def agent_history_detail(run_id: str) -> dict[str, Any]:
    record = read_run(run_id)
    if record is None:
        raise HTTPException(status_code=404, detail="এই Agent run পাওয়া যায়নি।")
    return record
