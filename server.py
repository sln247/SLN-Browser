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
    description="A lightweight Bangla/English web search starter.",
    version="0.1.0",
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
    return {"status": "ok", "app": "SLN Browser", "version": "0.1.0"}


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

    # A challenge/captcha page is not a valid empty search result.
    page_text = soup.get_text(" ", strip=True).lower()
    if "anomaly" in page_text or "captcha" in page_text or "automated" in page_text:
        raise RuntimeError("Search provider returned an anti-bot challenge.")

    results: list[dict[str, str]] = []
    for item in soup.select(".result"):
        link = item.select_one("a.result__a")
        snippet = item.select_one(".result__snippet")
        if not link:
            continue
        href = link.get("href", "").strip()
        title = link.get_text(" ", strip=True)
        if not href.startswith(("http://", "https://")) or not title:
            continue
        results.append({
            "title": title,
            "url": href,
            "snippet": snippet.get_text(" ", strip=True) if snippet else "",
        })
        if len(results) >= limit:
            break
    return results


@app.post("/api/search")
def search(payload: SearchRequest) -> dict[str, Any]:
    query = payload.q.strip()
    if not query:
        raise HTTPException(status_code=400, detail="Search query cannot be empty.")

    try:
        results = search_duckduckgo(query, payload.limit)
    except requests.RequestException as exc:
        raise HTTPException(
            status_code=502,
            detail="The search provider could not be reached. Please try again later.",
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    if not results:
        raise HTTPException(
            status_code=503,
            detail=(
                "The search provider returned no parseable results. "
                "It may have changed its page or restricted this request."
            ),
        )

    return {"query": query, "total_results": len(results), "results": results}
