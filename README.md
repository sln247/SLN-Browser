# SLN Browser

A lightweight, mobile-first Bangla/English web-search interface with a small FastAPI backend.

## Current features

- Responsive search page for Android and desktop browsers
- Bangla and English search queries
- DuckDuckGo HTML and Bing RSS queried concurrently; Wikipedia is also queried for general topic searches; Google News RSS is added for explicit news searches
- Duplicate result URLs removed before results are displayed
- Wikipedia (Bangla, then English) supplements general topic searches
- Each result identifies its source
- RSS publication dates are displayed when the source provides them
- News searches and general web searches receive separate result headings
- Recent searches stored locally in the browser
- Extractive snippet overview (not an AI-generated answer)
- Search endpoint: `POST /api/search`
- Health endpoint: `GET /api/health`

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

DuckDuckGo's public HTML results page and Bing's public RSS search feed are requested in parallel. Both are public interfaces rather than guaranteed commercial search APIs; they may rate-limit, block automated traffic, or change their response formats. SLN Browser merges available results and removes duplicate URLs. Explicit news queries also check Google News RSS for matching headlines.

The overview shown above results is made from snippets returned by the sources. It is extractive and is **not** an AI-generated answer. No AI model or paid API key is currently required.

This is a starter web application, not yet a full Android APK or a Chromium-based browser engine.


## Independent Browser Agent foundation (v0.7.0-dev)

SLN now includes its own lightweight HTML browser engine in `browser_engine.py`. It uses an isolated HTTP session per browser session and supports:
- Navigate to public HTTP/HTTPS HTML pages
- Extract page title, readable text, links and basic HTML forms
- Follow an extracted link by its index
- Submit basic GET/POST HTML forms with supplied field values
- A first transparent, rule-based task planner at `POST /api/agent/plan`

New endpoints:
- `POST /api/browser/navigate` — JSON: `{"url":"https://example.com"}`
- `POST /api/browser/click` — JSON: `{"session_id":"...","index":0}`
- `POST /api/browser/submit-form` — JSON: `{"session_id":"...","index":0,"fields":{"q":"hello"}}`
- `DELETE /api/browser/session/{session_id}` — explicitly close a session and release its HTTP connection pool; the oldest session is also closed when the 30-session capacity is exceeded.
- `POST /api/agent/plan` — JSON: `{"task":"Open https://example.com and inspect the page"}`
- `POST /api/agent/run` — JSON: `{"task":"Research a topic or open https://example.com"}`; searches when no URL is supplied, then reads up to 3 public HTML pages and returns extracted source snippets and step status.

**Important limitations:** this is an HTTP/HTML engine, not a full graphical browser. It does not execute page JavaScript, render pixels, scroll a viewport, or interact with JavaScript-only controls. The first bounded Agent runner can execute a limited read-only sequence: search (when no URL is supplied), open up to three public HTML pages, extract text, and return source URLs plus step status. It is rule-based, not LLM-driven; it does not execute JavaScript, log in, submit forms, or perform actions that modify websites. Private/local network destinations are blocked. Browser sessions are in-memory and are lost when the server restarts.

TinyFish is not used and no TinyFish account/API key is required.


## Persistent Agent run history

Agent runs are now recorded in a local SQLite database using Python's standard library. The database is created automatically on first run and is excluded from Git.

- `POST /api/agent/run` returns a `run_id` with the execution result.
- `GET /api/agent/history?limit=20` lists recent runs (maximum 50).
- `GET /api/agent/history/{run_id}` returns one saved run and its result.
- Set `SLN_AGENT_DB` to choose a database path; the default is `sln_agent.sqlite3`.

This adds durable run history, not yet resumable execution or long-term semantic memory. The current Agent remains rule-based and read-only. Run tests with `python -m unittest discover -s tests -v`.


## Agent document extraction

The read-only browser can extract text from public HTML, PDF, and DOCX URLs. PDF downloads are limited to 8 MB and the first 30 pages; extracted output is capped at 18,000 characters. DOCX archive entries and expanded size are bounded. Scanned PDFs need OCR, and sites returning HTTP 403 remain inaccessible. Search candidates must match at least two distinct topic terms (or the single term for a one-word query) including a title match.


## Optional OpenAI Agents SDK integration

SLN keeps its HTTP search and browser engine as the execution and safety boundary. When the optional OpenAI Agents SDK is installed and `OPENAI_API_KEY` is configured on the server, the Agent can synthesize the collected page evidence into a source-grounded answer. Without the SDK or key, the existing rule-based workflow continues to work.

Install the optional integration with `python -m pip install -r requirements-agent.txt`. Configure `OPENAI_API_KEY` and optionally `OPENAI_MODEL` through the server environment (the key is never sent to the browser UI). The current integration uses the SDK's Agent/Runner workflow for bounded evidence synthesis; it does not yet grant the model browser-control tools, login access, or permission to modify websites. Termux compatibility of the optional SDK has not been verified; the lightweight fallback remains available.


### OpenAI API on Android / Termux

The OpenAI Agents SDK is optional. If it cannot be installed (for example, when a native `jiter` wheel is unavailable on Android), SLN Browser can use the official OpenAI Responses REST API through the already-required `requests` package.

Set these variables in the server environment (never in the browser frontend or repository):

- `OPENAI_API_KEY` — required to enable OpenAI synthesis.
- `OPENAI_MODEL` — optional model override; defaults to `gpt-6.3-astra`.

The REST fallback sends only the task and bounded page evidence to `https://api.openai.com/v1/responses`, uses a 35-second request timeout, disables response storage, and falls back to the deterministic answer path on API/network errors. A working API key, model entitlement, network access, and billing are still required. The live API path must be tested with the user's own key; unit tests mock the HTTP response.


## Hybrid AI Planning (experimental)

When `OPENAI_API_KEY` is configured on the server, `POST /api/agent/run` can use the
optional Hybrid AI Planner. The model dynamically chooses between two application-owned,
read-only tools: `search_web` (SLN's existing search endpoint) and `open_page` (SLN's
validated HTTP Browser Engine). It can inspect tool results and choose a next step, rather
than following only the fixed Rule Planner sequence.

The deterministic Rule-Based Planner remains in place as the safety controller and fallback.
The model cannot make arbitrary network requests or execute JavaScript. The current limits
are four model turns, six tool calls, four opened pages, and 14,000 characters of collected
page evidence. URL validation, redirect validation, response-size limits and request timeouts
remain enforced by the Browser Engine. The model is not allowed to log in, submit forms,
purchase, post, delete, or modify websites. Page content is treated as untrusted evidence.

The Hybrid AI path uses the official OpenAI Responses API function-calling flow through the
already-required `requests` package; no new mandatory dependency is added. If the API is
disabled, unavailable, or returns an unusable response, the existing deterministic Agent
workflow runs instead. Configure `OPENAI_API_KEY` and optional `OPENAI_MODEL` only in the
server environment. Unit tests mock API responses; a live API call and Android/Termux runtime
have not been verified by those tests.

### Hybrid Agent: safe follow-link navigation

The Hybrid AI Planner can now call `click_link` after `open_page` to follow a numbered
link extracted from that same browser session. The model must reuse the returned
`session_id` and link `index`; the existing Browser Engine performs the navigation
and validates the destination and redirects. Followed pages count toward the same
four-page and six-tool-call limits, and only a small list of link labels is sent back
to the model. This remains read-only HTTP navigation: no JavaScript execution,
login, form submission, or website mutation. The feature is covered by mocked unit
tests; a live OpenAI API session and Android/Termux runtime still require testing.


## Optional TinyFish TinyAgent integration

SLN can delegate a user-directed website task to the official TinyFish TinyAgent cloud API. This enables JavaScript-rendered pages and real browser actions such as navigation, clicking, scrolling and form interaction without installing Chromium in Android/Termux.

Set `TINYFISH_API_KEY` in the server environment (never in frontend code or Git). The integration uses the official SSE endpoint `https://agent.tinyfish.ai/v1/automation/run-sse` and the `X-API-Key` header. No TinyFish SDK or extra Python dependency is required.

Example:

```bash
export TINYFISH_API_KEY="your_api_key"
```

Call `POST /api/agent/tinyfish/run` with JSON:

```json
{"url":"https://example.com","goal":"Open the page, inspect its main content and return a short summary."}
```

The endpoint returns the terminal result and a bounded list of progress events. It validates public HTTP/HTTPS URLs, keeps the API key server-side, applies request and response limits, and reports missing keys, credit errors, rate limits and timeouts. TinyFish usage is metered by the user's TinyFish account; live execution requires a valid key and available credits. In the AI Agent workspace, choose **TinyFish Cloud** to enter the target URL and run the natural-language goal; choose **SLN Local** to use the existing no-key workflow. Unit tests mock the HTTP response; a live API run requires the user's own TinyFish key.


### TinyFish live progress

The Agent workspace uses `POST /api/agent/tinyfish/stream` when TinyFish Cloud is selected. This endpoint proxies the official TinyAgent SSE stream to the browser, so STARTED, PROGRESS, HEARTBEAT, and COMPLETE events can be shown while the task is running. The original JSON endpoint `POST /api/agent/tinyfish/run` remains available for API clients that prefer a single final response. API keys remain server-side; no credentials are sent to the browser.
