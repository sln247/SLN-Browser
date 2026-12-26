from __future__ import annotations

from typing import Any
from urllib.parse import quote_plus

import requests
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

app = FastAPI(
    title="SLN Browser API",
    description="A lightweight Bangla/English search starter.",
    version="0.2.0",
)

app.mount("/static", StaticFiles(directory="static"), name="static")


class SearchRequest(BaseModel):
    q: str = Field(min_length=1, max_length=300)
    limit: int = Field(default=10, ge=1, le=20)


@app.get("/")
def home() -> FileResponse:
    return FileResponse("static/index.html")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "app": "SLN Browser", "version": "0.2.0"}


def search_duckduckgo(query: str, limit: int) -> list[dict[str, str]]:
    url = "https://html.duckduckgo.com/html/?q=" + quote_plus(query)
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
        ),
        "Accept-Language": "bn,en-US;q=0.9,en;q=0.8",
    }
    response = requests.get(url, headers=headers, timeout=15)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    page_text = soup.get_text(" ", strip=True).lower()
    if "anomaly" in page_text or "captcha" in page_text or "automated" in page_text:
        return []

    results: list[dict[str, str]] = []
    for item in soup.select(".result"):
        link = item.select_one("a.result__a")
        snippet = item.select_one(".result__snippet")
        if not link:
            continue
        href = link.get("href", "").strip()
        title = link.get_text(" ", strip=True)
        if href.startswith(("http://", "https://")) and title:
            results.append({
                "title": title,
                "url": href,
                "snippet": snippet.get_text(" ", strip=True) if snippet else "",
                "source": "DuckDuckGo",
            })
        if len(results) >= limit:
            break
    return results


def search_wikipedia(query: str, limit: int) -> list[dict[str, str]]:
    """Fallback search using Wikimedia's public MediaWiki API."""
    headers = {
        "User-Agent": "SLNBrowser/0.2 (personal learning project; contact: none)",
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
            response = requests.get(endpoint, params=params, headers=headers, timeout=15)
            response.raise_for_status()
            data = response.json()
            matches = data.get("query", {}).get("search", [])
            results = []
            for match in matches:
                page_title = match.get("title", "").strip()
                if not page_title:
                    continue
                results.append({
                    "title": page_title,
                    "url": f"https://{language}.wikipedia.org/wiki/{quote_plus(page_title.replace(' ', '_'))}",
                    "snippet": BeautifulSoup(
                        match.get("snippet", ""), "html.parser"
                    ).get_text(" ", strip=True),
                    "source": f"Wikipedia ({language})",
                })
            if results:
                return results
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
    if last_error:
        raise last_error
    return []


def make_summary(results: list[dict[str, str]]) -> str:
    """Create a transparent extractive overview; this is not an AI-generated answer."""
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

    try:
        results = search_duckduckgo(query, payload.limit)
        provider = "DuckDuckGo"
        if not results:
            results = search_wikipedia(query, payload.limit)
            provider = "Wikipedia fallback" if results else "none"
    except requests.RequestException as exc:
        raise HTTPException(
            status_code=502,
            detail="Search providers could not be reached. Check your internet connection and try again.",
        ) from exc

    if not results:
        raise HTTPException(
            status_code=503,
            detail="No results are available from DuckDuckGo or Wikipedia right now.",
        )

    return {
        "query": query,
        "total_results": len(results),
        "provider": provider,
        "summary": make_summary(results),
        "results": results,
    }
