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
- Submit safe basic GET/POST HTML forms only with an explicit `confirmed: true` flag from a direct localhost client; authentication, OTP, payment, purchase, transfer and other high-risk forms are blocked
- A first transparent, rule-based task planner at `POST /api/agent/plan`

New endpoints:
- `POST /api/browser/navigate` — JSON: `{"url":"https://example.com"}`
- `POST /api/browser/click` — JSON: `{"session_id":"...","index":0}`
- `POST /api/browser/submit-form` — JSON: `{"session_id":"...","index":0,"fields":{"q":"hello"},"confirmed":true}`. The endpoint is localhost-only, rejects requests without explicit confirmation, and blocks sensitive/high-risk forms.
- `DELETE /api/browser/session/{session_id}` — explicitly close a session and release its HTTP connection pool; the oldest session is also closed when the 30-session capacity is exceeded.
- `POST /api/agent/plan` — JSON: `{"task":"Open https://example.com and inspect the page"}`
- `POST /api/agent/run` — JSON: `{"task":"Research a topic or open https://example.com"}`; searches when no URL is supplied, then reads a bounded set of public pages through the selected SLN browser engine and returns extracted source snippets and step status. Transient page-read timeouts, connection failures and upstream 502/503/504 responses receive at most one short retry; 429 rate limits and policy/client errors are not retried. `POST /api/agent/start` starts the same workflow in the background and returns a `run_id`; poll `GET /api/agent/history/{run_id}` to see persisted step-by-step progress before the final result. Request cooperative cancellation with `POST /api/agent/history/{run_id}/cancel`; cancellation is checked between planner turns, tool calls and browser/search stages, while an already-running network request is allowed to finish or time out. Completed findings are retained. The Agent workspace exposes a Cancel button while a background run is active. Incomplete or cancelled runs with saved results can be continued through `POST /api/agent/history/{run_id}/resume`; the workspace offers a Resume button and skips previously collected source URLs.

**Important limitations:** SLN Local is an HTTP/HTML/document reader, not a graphical browser; it does not execute page JavaScript, render pixels or scroll a viewport. When the optional SLN Interactive CDP backend is configured, the Agent can use an isolated Chromium context to render JavaScript pages, follow links and scroll. The Agent never submits a form automatically. In SLN Interactive, it may fill visible public non-sensitive text fields when explicitly asked; if the user explicitly asks to submit, the server first checks that intent in the original task, then pauses and shows the exact form destination/method for a separate localhost-only Approve/Reject decision. Login, password, OTP, payment, purchase, transfer and other high-risk forms are blocked. AI-directed planning requires an optional OpenAI/Gemini provider key; without one, SLN uses its deterministic rule-based fallback. Private/local network destinations are blocked. Interactive browser sessions are bounded and closed after each Agent run.

SLN Browser does not use TinyFish APIs, accounts, SDKs or cloud dependencies. TinyFish is used only as a public product/architecture research reference; SLN's browser and Agent runtime are implemented independently.


## Persistent Agent run history

Agent runs are now recorded in a local SQLite database using Python's standard library. The database is created automatically on first run and is excluded from Git.

- `POST /api/agent/run` returns a `run_id` with the execution result.
- `GET /api/agent/history?limit=20` lists recent runs (maximum 50).
- `GET /api/agent/history/{run_id}` returns one saved run and its result.
- Set `SLN_AGENT_DB` to choose a database path; the default is `sln_agent.sqlite3`.

The Agent now persists bounded findings checkpoints as sources are read and automatically recovers interrupted runs on server startup. Recent Agent runs remain visible in the workspace, where partial/failed/cancelled tasks can be resumed after a restart; previously collected source URLs are skipped. This is findings-level recovery, not a full browser DOM/session snapshot. Hybrid AI planning remains optional, with the deterministic rule planner as fallback. Both paths remain non-submitting by default; explicit public form submission is available only in Interactive mode after a separate user approval. Text-field filling also requires an explicit request. Run tests with `python -m unittest discover -s tests -v`.


## Schema-driven Dataset Builder

Create a durable Dataset job with `POST /api/datasets` and JSON such as `{"query":"public universities in Bangladesh","fields":["Name","Website","Location"]}`. The Agent opens up to four independent public sources and returns one row per source. Every non-empty cell includes a source URL and a verbatim evidence quote that the existing structured-comparison validator checked against page text captured in that run. Unsupported fields remain blank instead of being guessed. Use `GET /api/datasets` to list jobs, `GET /api/datasets/{id}` for rows and evidence, `POST /api/datasets/{id}/cancel` to cancel, `GET /api/datasets/{id}/export.csv` to export, and `DELETE /api/datasets/{id}` to remove a terminal job.

Dataset management is localhost-only until SLN has user authentication. The local queue allows at most two concurrent Dataset jobs and retains up to 100 terminal jobs. Choose SLN Local HTTP by default or SLN Interactive CDP when configured. CSV export includes evidence columns and neutralizes spreadsheet formula prefixes. No TinyFish API, account or credits are required. However, schema-driven extraction uses the configured optional OpenAI/Gemini Agent provider; without one, the rule-based fallback may collect source rows but cannot guarantee extracted field values, so the job reports partial results and leaves unsupported cells blank. The current bounded workflow supports up to four source rows per job, not large multi-batch datasets.

## Scheduled web monitoring

SLN includes its own lightweight, read-only search monitor. Create a monitor with `POST /api/monitors` using `query` and `interval_minutes` (15 minutes to 7 days), list monitors with `GET /api/monitors`, pause/resume with `PATCH /api/monitors/{id}`, view snapshots/history with `GET /api/monitors/{id}`, and delete with `DELETE /api/monitors/{id}`. These management endpoints accept direct localhost clients only because the app has no user-account system.

The scheduler uses the existing public SLN search providers and the existing SQLite database. It stores bounded search-result snapshots, detects changes between checks, keeps the latest 20 events per monitor, and limits the system to 20 active monitors. Due jobs are claimed atomically so multiple application workers do not normally execute the same scheduled check; overdue monitors are picked up after a restart. This monitors public search-result changes, not full-page DOM changes or authenticated websites. It does not log in, submit forms, or modify sites, and it requires no TinyFish service or paid API key.

## Agent document extraction

The read-only browser can extract text from public HTML, PDF, and DOCX URLs. PDF downloads are limited to 8 MB and the first 30 pages; extracted output is capped at 18,000 characters. DOCX archive entries and expanded size are bounded. Scanned PDFs need OCR, and sites returning HTTP 403 remain inaccessible. Search candidates must match at least two distinct topic terms (or the single term for a one-word query) including a title match.


## Optional Android Chrome connection (experimental)

On Android 11 or newer, SLN can optionally connect to Chrome for Android through Termux Wireless Debugging. The Browser workspace includes a localhost-only pairing form: enable Developer options and Wireless debugging on the phone, choose **Pair device with pairing code**, then enter the displayed IP, pairing port, six-digit code and the separate connection port shown on the main Wireless debugging screen. If Chrome's DevTools socket is not exposed, enable **Enable command line on non-rooted devices** at `chrome://flags/#enable-command-line-on-non-rooted-devices` and restart Chrome. SLN sends the one-time code to the local `adb pair` process through stdin (not process arguments or logs), connects to the paired device, launches Google Chrome Stable, forwards `localabstract:chrome_devtools_remote` to `127.0.0.1:9222`, and verifies Chrome's `/json/version` endpoint before enabling the direct Native CDP engine.

This feature requires the optional Termux `android-tools` package, the optional Python dependency in `requirements-android.txt` (`websocket-client`), and an authenticated Wireless Debugging pairing. Install the optional pieces in Termux with `pkg install android-tools` and `python -m pip install -r requirements-android.txt`. The ADB bridge selects SLN's direct Native CDP client so Termux does not need Playwright Python's bundled Node runtime; desktop hosts can continue using the optional Playwright backend. SLN does not install packages or enable Android Developer options automatically. It accepts only private/local IPv4 targets, uses no shell, applies command timeouts, and exposes pairing routes only to direct localhost clients. Disconnect removes SLN's fixed CDP forward and the selected ADB connection. Android OEM/browser variations mean the feature remains experimental until tested on the target phone; no Android-device success is claimed by desktop CI.

## Optional AI provider integrations

SLN keeps search, page reading, tool execution and safety limits inside its own server. AI providers can help synthesize source-grounded answers and select the next read-only browser step. API keys stay on the server; no provider key is sent to the browser UI.

### Provider selection

Configure these environment variables on the server:

- `SLN_AI_PROVIDER` — `auto` (default), `openai`, or `gemini`.
- `OPENAI_API_KEY` and optional `OPENAI_MODEL` — OpenAI provider; model defaults to `gpt-6.3-astra`.
- `GEMINI_API_KEY` and optional `GEMINI_MODEL` — Gemini provider; model defaults to `gemini-3.8-flash`.

In `auto` mode, SLN preserves backward compatibility by preferring OpenAI when `OPENAI_API_KEY` exists, otherwise it selects Gemini when `GEMINI_API_KEY` exists. Set `SLN_AI_PROVIDER=gemini` to explicitly choose Gemini when both keys are present. If the selected provider has no key or fails, SLN uses the deterministic fallback; it does not silently send data to a different provider.

### OpenAI on Android / Termux

The OpenAI Agents SDK is optional. When it is unavailable (for example, because a native wheel cannot be installed on Android), SLN uses the official OpenAI Responses REST API through the already-required `requests` package. The request uses a bounded evidence payload, a 35-second timeout and `store: false`. Termux can therefore keep the default lightweight dependency set.

### Gemini REST integration

Gemini uses Google's official REST APIs through `requests`; no Google SDK or additional Python dependency is required. Evidence synthesis uses `generateContent`; the Hybrid AI Planner uses the official Interactions API function-calling flow with the same server-owned bounded browser tools and existing URL, page, evidence and tool-call limits. The planner uses stateless requests with `store: false` and replays the bounded interaction steps locally. The default model is `gemini-3.8-flash` (override with `GEMINI_MODEL`). See Google's [REST API reference](https://ai.google.dev/api/generate-content), [function-calling guide](https://ai.google.dev/gemini-api/docs/function-calling), and [model list](https://ai.google.dev/gemini-api/docs/models). A live API call still requires a valid Google AI Studio API key, model access, network connectivity and any applicable quota/billing.

Unit tests mock both providers. They verify request shape, key placement, tool-call handling and deterministic fallback, but do not claim a live provider call or Android/Termux network test.


## Hybrid AI Planning (experimental)

When an AI provider is configured on the server, `POST /api/agent/run` can use the
optional Hybrid AI Planner. The model dynamically chooses between application-owned,
bounded tools: `search_web` (SLN's existing search endpoint), `open_page` (read one page),
`open_pages` (read 2–4 independent sources concurrently), and `click_link` (follow a link
from an opened page). It can inspect tool results and choose a next step, rather than
following only the fixed Rule Planner sequence.

The deterministic Rule-Based Planner remains in place as the safety controller and fallback.
The model cannot make arbitrary network requests, execute arbitrary code or inject JavaScript. When SLN Interactive is selected, the isolated browser itself executes the website's JavaScript to render the page. The current limits
are four model turns, six tool calls, four opened pages, at most three concurrent page
workers, and 14,000 characters of collected page evidence. URL validation, redirect validation, response-size limits and request timeouts
remain enforced by the Browser Engine. The model may fill a visible public non-password text/search field only when the user explicitly asks; it is not allowed to log in, submit forms, purchase, post, delete, or modify website data. Page content is treated as untrusted evidence.

The Hybrid AI path supports OpenAI Responses function calling and Gemini Interactions API function calling through the already-required `requests` package. The `open_pages` tool reserves page budget before starting workers, uses separate BrowserSession instances, preserves source order, and retains successful results when one source fails; no new mandatory dependency is added. If the selected API is disabled, unavailable, or returns an unusable response, the existing deterministic Agent workflow runs instead. Configure `SLN_AI_PROVIDER`, the selected provider key, and optional model name only in the server environment. Unit tests mock API responses; live API calls and Android/Termux network execution have not been verified by those tests.

### Hybrid Agent: safe follow-link navigation

The Hybrid AI Planner can call `click_link` after `open_page` to follow a numbered
link extracted from that same browser session. When SLN Interactive is selected, it
can also call `scroll_page` to reveal lazy-loaded content. The model reuses the returned
`session_id` and link `index`; the selected Browser Engine validates the destination
and redirects. Followed pages count toward the same four-page and six-tool-call limits,
and only bounded page evidence is sent back to the model. The workflow remains non-submitting:
no login or unapproved form submission. Public form submission requires an explicit request and a separate run-bound approval; sensitive/high-risk forms are blocked. Explicit field filling is limited to the current run's own interactive sessions. With SLN Local, navigation is HTTP/HTML;
with SLN Interactive, the browser renders JavaScript pages. The feature is covered by
mocked unit tests; a live CDP browser and Android/Termux runtime still require testing.


## Optional SLN Interactive Browser (Playwright/CDP)

SLN now has an independently implemented interactive browser adapter that connects to a trusted Chromium browser through the Chrome DevTools Protocol. It is separate from TinyFish and does not call TinyFish APIs.

This adapter is optional and is deliberately excluded from the base Termux dependencies:

1. Install the optional Python client with `pip install -r requirements-browser.txt`.
2. Configure `SLN_BROWSER_CDP_ENDPOINT` on the server, for example a **private** local CDP endpoint such as `http://127.0.0.1:9222`.
3. Restart the server. The Browser page checks `GET /api/browser/capabilities` and enables the interactive engine only when both Playwright and the endpoint are configured.

The interactive API provides:
- `POST /api/browser/interactive/navigate` — create an isolated browser context and open a public URL.
- `POST /api/browser/interactive/click` — click a CSS selector or follow a link index. Potentially mutating controls require explicit confirmation.
- `POST /api/browser/interactive/type` — fill a field without submitting its form.
- `POST /api/browser/interactive/scroll` — scroll the page.
- `POST /api/browser/interactive/screenshot` — return a bounded PNG screenshot.
- `DELETE /api/browser/interactive/session/{session_id}` — close the context.

Interactive control endpoints accept direct localhost clients only. Do not expose the CDP endpoint or this unauthenticated local application through a public reverse proxy. Requests initiated by pages are checked against the existing public-URL validator, but DNS rebinding is not fully eliminated; do not use this as a public multi-user browser service yet.

Playwright's CDP connection supports Chromium-based browsers. It is lower-fidelity than Playwright's native browser protocol. Android Chrome control through ADB is a separate experimental route and has **not** been verified by SLN on a real Android/Termux device. The default SLN HTTP browser remains available without installing Playwright or Chromium. The Browser workspace and AI Agent can both select this backend when it is configured. The Agent resolves both browser engines through the shared `BrowserBackend` protocol in `browser_backends.py`, keeping engine-specific navigation, link, scroll and cleanup behavior behind one SLN-owned contract. The Agent reuses bounded open_page/open_pages/click_link/scroll_page tools through Playwright and may call `fill_field` only after an explicit text-entry request. Password, one-time-code and payment fields are excluded. The Agent cannot submit a form unless the user explicitly asked and then separately approved the exact destination and method; high-risk forms remain blocked. Agent-owned Local HTTP and Interactive browser sessions are closed after extraction or at the end of every Agent run. A dedicated GitHub Actions browser-smoke job now runs against real headless Linux Chromium over CDP and verifies navigation, typing, click, scroll, screenshot, mutation confirmation and session cleanup. Android Chrome/Termux ADB integration remains unverified.


## Architecture and source audit

- [TinyFish product/API research and implementation roadmap](TINYFISH_RESEARCH_AND_ROADMAP.md)
- [Open-source source-code and license audit](OPEN_SOURCE_CODE_AUDIT.md)

## TinyFish API policy

SLN Browser intentionally does **not** call TinyFish APIs or require a TinyFish account, API key, wallet credit, SDK or hosted browser. TinyFish's public product/API analysis is documented in [TINYFISH_RESEARCH_AND_ROADMAP.md](TINYFISH_RESEARCH_AND_ROADMAP.md); the production browser/agent functionality is being implemented independently in SLN.
## Structured extraction and source comparison

When the optional Hybrid AI Planner is enabled, extraction and comparison tasks can return a structured field report alongside the narrative answer. Each field records values separately by opened source URL, includes a verbatim evidence quote, and is marked as consistent, conflicting, or not found. The server accepts only URLs opened during the current run and validates each quote and value against captured page text. The report is bounded to 12 fields and four source values per field; unsupported or missing values are not filled in. The UI displays evidence and source links in the AI Agent, Data Extractor, and Compare workspaces. Unit tests mock provider calls; live provider accuracy still requires user-side testing.
