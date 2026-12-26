# SLN Browser

A lightweight, mobile-first Bangla/English browser and web-search interface with a small FastAPI backend.

## Current starter features

- Responsive search page for Android and desktop browsers
- Bangla and English interface labels
- Search endpoint: `POST /api/search`
- Health endpoint: `GET /api/health`
- Search results link to their original websites
- Clear error reporting when the upstream search provider blocks or changes its response

## Run locally in Termux

1. Install Python and create a project folder.
2. Install dependencies:

```bash
pip install -r requirements.txt
```

3. Start the server:

```bash
uvicorn server:app --host 0.0.0.0 --port 8000
```

4. Open `http://127.0.0.1:8000` in the phone browser.

## API

- `GET /api/health`
- `POST /api/search` with JSON body: `{"q":"Bangladesh","limit":10}`

Interactive API documentation is available at `/docs`.

## Important limitations

The starter uses DuckDuckGo's public HTML results page without an official API key. Public search pages can rate-limit, block automated requests, or change their markup. This project reports those failures rather than inventing results. For dependable production search, connect a supported search API/provider and store its key in an environment variable.

This is a starter web application, not yet a full Android APK or a Chromium-based browser engine.
