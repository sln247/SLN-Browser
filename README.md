# SLN Browser

A lightweight, mobile-first Bangla/English web-search interface with a small FastAPI backend.

## Current features

- AI Browser Agent task panel: submit a website URL and natural-language goal
- Live TinyFish Agent SSE event relay (progress, live browser URL, final result)
- TinyFish API key is read only from the server environment; it is never sent to the frontend
- Existing multi-source search remains available

- Responsive search page for Android and desktop browsers
- Bangla and English search queries
- DuckDuckGo HTML and Bing RSS queried concurrently; Wikipedia is also queried for general topic searches; Google News RSS is added for explicit news searches
- Duplicate result URLs removed before results are displayed
- Wikipedia (Bangla, then English) supplements general topic searches and remains a fallback source
- Each result identifies its source\n- RSS publication dates are displayed when the source provides them\n- News searches and general web searches receive separate result headings\n- Duplicate result URLs and exact duplicate titles are filtered
- Recent searches stored locally in the browser
- Extractive snippet overview (not an AI-generated answer)
- Search endpoint: `POST /api/search`
- Health endpoint: `GET /api/health`
- Agent stream endpoint: `POST /api/agent/stream` (requires `TINYFISH_API_KEY`)

## Run locally in Termux

Install dependencies:

```bash
python -m pip install -r requirements.txt
```

Start the server:

```bash
python -m uvicorn server:app --host 127.0.0.1 --port 8000 --loop asyncio --http h11
```

Open `http://127.0.0.1:8000` in the Android browser.

## API

- `GET /api/health`
- `POST /api/search` with JSON body: `{"q":"Bangladesh","limit":10}`
- Interactive API documentation: `/docs`

## Search behavior and limitations

DuckDuckGo's public HTML results page and Bing's public RSS search feed are requested in parallel. Both are public interfaces rather than guaranteed commercial search APIs; they may rate-limit, block automated traffic, or change their response formats. SLN Browser merges available results and removes duplicate URLs. If neither web source returns results, it tries the Wikimedia MediaWiki search API in Bangla and then English. Explicit news queries also check Google News RSS for matching headlines.

The overview shown above results is made from snippets returned by the sources. It is extractive and is **not** an AI-generated answer. No AI model or paid API key is currently required.

This is a starter web application, not yet a full Android APK or a Chromium-based browser engine.
