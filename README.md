# SLN Browser

A mobile-first Bangla/English search interface with a TinyFish-powered AI Browser Agent, built on FastAPI.

## Current features

- Responsive search page for Android and desktop browsers
- Bangla and English search queries
- DuckDuckGo HTML and Bing RSS queried concurrently
- Wikipedia supplements general topic searches; Google News RSS is added for explicit news searches
- Duplicate result URLs and exact duplicate titles are filtered
- Each result identifies its source; RSS publication dates are displayed when available
- Recent searches stored locally in the browser
- Extractive snippet overview (not an AI-generated answer)
- AI Browser Agent task panel: submit a website URL and a natural-language goal
- Live TinyFish Agent SSE event relay: progress, live browser URL, and final result
- TinyFish API key is read only from the server environment and is never sent to the frontend

## TinyFish Agent setup

Create an API key in the TinyFish dashboard, then set it in the same Termux session before starting SLN Browser:

```bash
export TINYFISH_API_KEY="your_tinyfish_api_key"
```

Do not paste the key into the browser, frontend files, or GitHub. The Agent uses TinyFish's documented streaming endpoint:
`POST https://agent.tinyfish.ai/v1/automation/run-sse`.

The Agent panel requires a starting website URL and a natural-language goal. TinyFish performs the hosted browser execution; SLN Browser provides the user interface and secure FastAPI relay. Search and Fetch API adapters and an independent browser engine are future work.

## Run locally in Termux

Install dependencies:

```bash
python -m pip install -r requirements.txt
```

Set the API key (required only for the AI Agent):

```bash
export TINYFISH_API_KEY="your_tinyfish_api_key"
```

Start the server:

```bash
python -m uvicorn server:app --host 127.0.0.1 --port 8000 --loop asyncio --http h11
```

Open `http://127.0.0.1:8000` in the Android browser.

## API

- `GET /api/health`
- `POST /api/search` with JSON body: `{"q":"Bangladesh","limit":10}`
- `POST /api/agent/stream` with JSON body: `{"url":"https://example.com","goal":"Extract the pricing plans"}`
- Interactive API documentation: `/docs`

## Search behavior and limitations

DuckDuckGo's public HTML results page and Bing's public RSS search feed are requested in parallel. These are public interfaces rather than guaranteed commercial search APIs; they may rate-limit, block automated traffic, or change their response formats. Explicit news queries also check Google News RSS. The overview shown above results is extractive and is not an AI-generated answer.

## Current scope

This release adds the first TinyFish-powered Agent workflow while preserving the existing search feature. It is not yet a standalone Chromium browser, Android APK, or a full independent browser automation engine. Live Agent use requires a valid TinyFish API key and may incur metered usage charges.