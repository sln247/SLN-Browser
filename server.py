from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any
from urllib.parse import quote_plus, urlsplit, urlunsplit
import xml.etree.ElementTree as ET
import re
import os
import json
from email.utils import parsedate_to_datetime

import requests
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

APP_VERSION = "0.6.0"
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


class SearchRequest(BaseModel):
    q: str = Field(min_length=1, max_length=300)
    limit: int = Field(default=10, ge=1, le=20)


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


def query_terms(query: str) -> list[str]:
    # Unicode-aware tokenization supports Bangla and English.
    ignored = {
        "কি", "কেন", "কিভাবে", "কীভাবে", "কবে", "কোথায়", "কোথায়",
        "হবে", "হয়", "হয়", "পারবে", "পারে", "করবে", "করেছে",
        "the", "is", "are", "was", "were", "a", "an", "and", "or",
        "of", "to", "in", "on", "for", "with", "how", "what", "when",
    }
    return [
        token for token in re.findall(r"[^\W_]+", query.lower(), flags=re.UNICODE)
        if len(token) > 1 and token not in ignored
    ]


def filter_relevant_results(
    query: str, results: list[dict[str, str]]
) -> list[dict[str, str]]:
    """Remove explicit adult results; rank relevance without hiding all results."""
    terms = query_terms(query)
    adult_terms = (
        "porn", "xxx", "xvideos", "xnxx", "xhamster", "pornhub",
        "onlyfans", "sex video", "adult video", "nude", "nudes",
        "hentai", "erotic", "১৮+", "অশ্লীল", "পর্ন", "নগ্ন",
    )
    safe_results = []
    scored: list[tuple[int, dict[str, str]]] = []
    for item in results:
        title = item.get("title", "").lower()
        snippet = item.get("snippet", "").lower()
        url = item.get("url", "").lower()
        combined = f"{title} {snippet} {url}"
        if any(term in combined for term in adult_terms):
            continue
        safe_results.append(item)
        title_hits = sum(1 for term in terms if term in title)
        snippet_hits = sum(1 for term in terms if term in snippet)
        score = title_hits * 3 + snippet_hits
        scored.append((score, item))

    if not safe_results:
        return []
    # Prefer matching results, but never turn a provider's valid response
    # into an empty page solely because a strict keyword check missed it.
    matching = [item for score, item in scored if score > 0]
    return matching if matching else safe_results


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
    results = merge_results(ordered_groups, 40)
    results = filter_relevant_results(query, results)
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
    }


class AgentTaskRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    goal: str = Field(min_length=3, max_length=4000)


def validate_agent_url(value: str) -> str:
    parts = urlsplit(value.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise HTTPException(status_code=400, detail="শুরু করার ওয়েবসাইটের সঠিক http/https URL দিন।")
    if parts.username or parts.password:
        raise HTTPException(status_code=400, detail="URL-এর মধ্যে username/password দেওয়া যাবে না।")
    return value.strip()


@app.post("/api/agent/stream")
def stream_agent_task(payload: AgentTaskRequest):
    """Relay TinyAgent's live SSE events without exposing the server-side API key."""
    api_key = os.environ.get("TINYFISH_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(
            status_code=503,
            detail="TinyFish API key সেট করা নেই। Termux-এ TINYFISH_API_KEY environment variable দিন।",
        )

    target_url = validate_agent_url(payload.url)
    request_body = {
        "url": target_url,
        "goal": payload.goal.strip(),
        "browser_profile": "lite",
        "agent_config": {"max_duration_seconds": 300},
    }

    def event_stream():
        try:
            with requests.post(
                "https://agent.tinyfish.ai/v1/automation/run-sse",
                headers={
                    "X-API-Key": api_key,
                    "Accept": "text/event-stream",
                    "Content-Type": "application/json",
                },
                json=request_body,
                stream=True,
                timeout=(20, 360),
            ) as response:
                response.encoding = "utf-8"
                if response.status_code >= 400:
                    detail = "TinyFish API request failed (" + str(response.status_code) + ")."
                    yield "event: error\ndata: " + json.dumps({"message": detail}) + "\n\n"
                    return
                for line in response.iter_lines(decode_unicode=True):
                    if line:
                        yield line + "\n"
                    else:
                        yield "\n"
        except requests.RequestException as exc:
            yield "event: error\ndata: " + json.dumps(
                {"message": "TinyFish connection error: " + type(exc).__name__}
            ) + "\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
