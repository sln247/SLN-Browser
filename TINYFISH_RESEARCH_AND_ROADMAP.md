# TinyFish Research and SLN Browser Engineering Roadmap

**Audit date:** 2026-12-27  
**Repository baseline:** `main` at `ac848aa2f1a56563d927500a5affe7244f2e6c56953883cab4128f322b691be0`

This document separates publicly documented TinyFish behavior, open-source reference code, and SLN's independently implemented capabilities. It is not a claim that SLN has already reached feature parity.

## 1. What TinyFish actually provides

TinyFish is a collection of web-access primitives and higher-level agent products, not one open-source browser package.

| TinyFish product | Publicly documented responsibility | Public API surface |
|---|---|---|
| Mako | Web-native model for live workflows | Hosted model/product; no public source code for the hosted model is implied |
| TinySearch | Ranked web search results with URLs and snippets | TinySearch API (base host: `api.search.tinyfish.ai`) |
| TinyFetch | Fetch a URL and return cleaned Markdown, HTML or JSON, including rendered pages | TinyFetch API (base host: `api.fetch.tinyfish.ai`) |
| TinyBrowser | Managed cloud Chromium session controlled through CDP/Playwright/Puppeteer | `POST https://api.browser.tinyfish.ai` creates a session and returns `cdp_url`; `DELETE https://api.browser.tinyfish.ai/{session_id}` closes it |
| TinyAgent | Natural-language goal execution with browser navigation and actions | `POST https://agent.tinyfish.ai/v1/automation/run`, `run-async`, `run-sse`, `run-batch` |
| TinyResearch | Multi-source research and cited reports | `POST https://agent.tinyfish.ai/v1/automation/run-research` |
| TinyMonitor | Scheduled checks for changes | Product API documented by TinyFish |
| TinySet | Structured datasets collected from the live web | Product API documented by TinyFish |

TinyFish also documents supporting infrastructure beyond the named APIs: built-in LLM inference for TinyAgent, residential proxies, anti-bot handling at the infrastructure layer, screenshots/logs/source-URL storage, TinyVault credentials, reusable TinyProfiles, proxy configuration, live browser preview, SDKs and MCP integrations. TinyAgent requests can set an output schema, browser profile, proxy config, step/duration limits, webhook, profile and vault credential scopes. An independent SLN design must address these separately through an optional model provider, safe encrypted secrets, isolated profiles, session lifecycle, proxy policy, observable runs and an inspectable live session; the public cookbook alone does not provide this hosted infrastructure.

The official TinyAgent request body includes `url` and `goal`, with optional `output_schema`, `browser_profile`, `proxy_config`, `agent_config`, `webhook_url`, profile and vault fields. SLN has analyzed this documented contract but intentionally does not call the TinyAgent API or retain a TinyFish adapter.

TinySearch is a `GET` request to `https://api.search.tinyfish.ai?query=...`; TinyFetch is a `POST` to `https://api.fetch.tinyfish.ai` with a `urls` array. Both require the same `X-API-Key` header but are free within Hobby allowances. TinyBrowser session creation returns a CDP WebSocket URL that can be passed to Playwright's `connect_over_cdp`; the hosted browser itself is metered.

Official references:
- Product/API map: https://docs.tinyfish.ai/
- TinyAgent API reference: https://docs.tinyfish.ai/tinyagent/api/agent
- TinyBrowser: https://docs.tinyfish.ai/tinybrowser/index
- Pricing: https://www.tinyfish.ai/pricing

### Current pricing distinction (checked 2026-12-27)

- TinySearch: Hobby allowance is free (500 requests/hour, 30 requests/minute).
- TinyFetch: Hobby allowance is free (1,000 URLs/day, 150 URLs/minute).
- TinyAgent: $0.016 per agent step.
- TinyBrowser: $0.002 per browser minute.
- TinyResearch: $2 per Deep report; $3 per Max report.
- TinyMonitor: $0.005 per check.
- TinySet: $0.10 per row.

TinySearch and TinyFetch still require account/API authentication and have usage limits. TinyAgent, TinyBrowser and the higher-level products draw from the TinyFish wallet. SLN documents these distinctions for research only and does not expose a TinyFish Cloud selection in its runtime.

## 2. Public source code versus private service

The public repository `tinyfish-io/tinyfish-cookbook` is MIT licensed. It contains examples, recipes, integrations and workflow patterns. It is **not** the source code for TinyFish's hosted browser fleet, proprietary agent runtime, anti-bot infrastructure, proxies, profiles or wallet/billing platform.

Reference repository: https://github.com/tinyfish-io/tinyfish-cookbook  
License: https://github.com/tinyfish-io/tinyfish-cookbook/blob/main/LICENSE

Use the cookbook to study public examples and architecture patterns. If any substantial code is copied, preserve its MIT copyright and license notice. Prefer independent implementations of general patterns such as search/fetch separation, parallel source gathering, deduplication, progress events, structured outputs and typed failures. Do not imply access to TinyFish's private implementation.

## 3. Open-source component audit

The user's shared research starting point was https://github.com/topics/ai-agents. The repositories below were reviewed as relevant candidates; a topic page is a discovery index, not a license grant for every project.

| Project | License reported by GitHub | What it contributes | SLN decision |
|---|---|---|---|
| [browser-use](https://github.com/browser-use/browser-use) | MIT | Python browser agent built on browser-harness/CDP | Strong reference, but its current package also brings Pydantic AI, Google GenAI, MCP and image dependencies; do not make it mandatory for Termux. |
| [browser-harness](https://github.com/browser-use/browser-harness) | MIT | Focused CDP harness for controlling a real Chrome browser, with reusable page helpers | Worth benchmarking as a lightweight alternative to a custom Playwright adapter; Python 3.11+ and additional CDP/websocket/image dependencies still need device testing. |
| [Playwright](https://github.com/microsoft/playwright) | Apache-2.0 | Real browser automation: navigation, locators, click, type, scroll, screenshots and browser contexts | Preferred automation protocol/backend target. Android automation is experimental and requires ADB plus supported Chrome; do not claim Termux support until tested. |
| [Crawl4AI](https://github.com/unclecode/crawl4ai) | Apache-2.0 | Browser-backed crawling and clean/structured extraction | Optional extraction backend only; it requires browser setup and has a non-default attribution requirement. Do not add it to Termux base dependencies. |
| [Trafilatura](https://github.com/adbar/trafilatura) | Apache-2.0 | Main-content and metadata extraction from web pages | Candidate lightweight extraction enhancement after dependency and performance tests. |
| [smolagents](https://github.com/huggingface/smolagents) | Apache-2.0 | Model/tool-agnostic agent loop | Useful design reference or optional runtime; SLN can keep its bounded native tool loop to avoid unnecessary framework weight. |
| [LangGraph](https://github.com/langchain-ai/langgraph) | MIT | Stateful, long-running workflow orchestration | Useful reference for resumable state and workflows; not a browser engine and not required for the first implementation. |
| [Agno](https://github.com/agno-agi/agno) | Apache-2.0 | Agent platform and orchestration | Reference only until a concrete feature justifies its dependency footprint. |
| [Firecrawl](https://github.com/firecrawl/firecrawl) | AGPL-3.0 | Self-hosted web search/crawl/extract infrastructure | Do not copy or embed casually. AGPL obligations and the larger deployment stack require a separate legal/technical decision. |
| [SearXNG](https://github.com/searxng/searxng) | AGPL-3.0 | Self-hosted metasearch aggregation | Optional external search service; not a library to bundle into SLN without reviewing AGPL obligations. |
| [AutoGPT](https://github.com/Significant-Gravitas/AutoGPT) | GitHub API reports `NOASSERTION` | Broad agent platform/workflows | No code adoption until the exact applicable license for the selected component is manually verified. |

The license labels above are repository-level metadata, not legal advice. Before copying code, inspect the exact file, package license, transitive dependencies, notices and version. A repository's license does not automatically cover external services or dependencies.

### Android / Termux browser constraint

Playwright documents experimental Android automation through ADB, with Chrome 105+ and a Chrome flag enabled. This is a possible path to controlling Android Chrome, but it is not the same as installing a normal desktop Chromium browser inside Termux. It must be proven on the actual target device before being offered as a supported engine.

Playwright Python's official CDP connection method is documented at https://playwright.dev/python/docs/api/class-browsertype#browser-type-connect-over-cdp. Its official host system requirements list Windows, macOS and supported Linux distributions, not Android/Termux. For that reason the ADB path selects SLN's own direct CDP WebSocket client rather than assuming Playwright Python runs on Android.  
References: https://playwright.dev/python/docs/intro and https://playwright.dev/docs/api/class-android

## 4. SLN Browser current audited baseline

Current `main` contains:
- FastAPI server and mobile-first HTML UI.
- Public search adapters using DuckDuckGo HTML, Bing RSS, Google News RSS and Wikipedia.
- A lightweight `requests` + BeautifulSoup HTTP browser.
- HTML, PDF and DOCX extraction.
- Basic navigation, extracted-link following and a separate basic HTML form endpoint.
- Deterministic planning and an optional bounded OpenAI/Gemini tool loop.
- Multi-source reads, relevance filtering, structured comparison and SQLite run history.
- No TinyFish runtime adapter; TinyFish is documented as a research reference only.

The SLN Local HTTP browser does **not** render a graphical page, execute page JavaScript, type into arbitrary controls, scroll a viewport, capture screenshots, or control JavaScript-only widgets. Its form endpoint is not equivalent to a general interactive browser agent. SLN does not delegate execution to TinyFish Cloud; all runtime browser actions must use SLN-owned engines.

The current default dependency set is intentionally small: FastAPI, Uvicorn, Requests, BeautifulSoup and pypdf. The optional OpenAI Agents package is separated into `requirements-agent.txt`.

The PR #49 CI workflow completed successfully: 192 unit tests passed on each of Python 3.11, 3.12, 3.13 and 3.14, and the dedicated headless Chromium/CDP browser-smoke job passed (2 tests). This verifies CI tests only; it does not verify live public-provider reliability or Android/Termux ADB integration.

## 5. Target SLN architecture

Build SLN as an independent, capability-driven system:

1. **Task interface and intent parser** — understand Bangla/English goals and expected outputs.
2. **Planner and policy gate** — create bounded plans, classify read-only versus mutating actions, require explicit confirmation for mutations.
3. **Workflow runtime** — execute, retry, checkpoint, cancel and resume tasks; stream truthful progress.
4. **Tool registry** — typed tools with declared capabilities and input/output schemas.
5. **Search adapters** — existing public providers plus optional self-hosted search services.
6. **Fetch/extraction adapters** — lightweight HTTP reader first; optional Trafilatura/Crawl4AI adapters after testing.
7. **Browser backend interface** — keep the HTTP reader as a low-resource fallback; add a Playwright/CDP backend and investigate the experimental Android/ADB bridge. Remote browser providers must remain optional.
8. **Evidence and result layer** — deduplicate sources, retain exact URLs and quotes, validate structured extraction, cite every supported claim.
9. **Product workflows** — Research, Extract, Compare, Monitor and Dataset Builder on the shared runtime.
10. **History and security** — persistent run state, audit trail, session ownership/expiry, SSRF and DNS-rebinding protection, secret redaction and explicit action confirmation.

Core local operation must not depend on TinyFish, a paid cloud browser or a paid LLM. LLM providers can be optional adapters; when none is configured, the UI must accurately identify deterministic mode and its limits. Never expose API keys to frontend code or logs.

## 6. Implementation order and definition of done

### Phase 0 — transparency and audit (merged in PR #31)
- Do not integrate TinyFish APIs, accounts, SDKs or hosted dependencies; keep product/API analysis in documentation only.
- Publish this source/license/capability audit.
- Keep SLN Local selected by default.

### Phase 1 — browser backend contract (in progress)
- Added `GET /api/browser/capabilities` and an optional Playwright/CDP backend behind a separate dependency file.
- Added Browser-workspace controls for navigation, link following, field fill, click, scroll and screenshots when the backend is configured.
- The Agent routes bounded `open_page`, `open_pages`, `click_link`, optional `scroll_page`, and explicit-request `fill_field` tools through the selected backend. Scroll and fill are advertised only when the Interactive backend is configured; fill is restricted to the current run's own sessions, omits password/OTP/payment fields from page metadata, and blocks them server-side. The separate `request_form_submit` tool is available only in cancellable background runs and pauses for the run-bound approval gate.
- The Agent reads public pages; in SLN Interactive it can fill visible non-password text/search fields only after an explicit user request, without submitting forms. Per-page sessions are closed after extraction and any remaining Local HTTP or Playwright sessions are closed in a final cleanup path.
- Added a formal synchronous `BrowserBackend` Protocol and explicit Local HTTP / Playwright CDP adapters in `browser_backends.py`; contract tests verify engine selection and delegation. Browser workspace's direct control endpoints still use the interactive backend API and can be consolidated in a later pass.

### Phase 2 — real browser execution (implementation in progress)
- Added an optional Playwright 1.66.1 client that connects to a server-configured Chromium CDP endpoint.
- Added bounded sessions, per-request public-URL checks, timeouts, text/screenshot limits, localhost-only control routes, and explicit confirmation for likely mutating controls.
- Hardened the configured Chromium CDP endpoint: only loopback HTTP/WebSocket endpoints (localhost, 127.0.0.1 or ::1) are accepted; remote hosts, non-loopback addresses, embedded credentials, unsupported schemes and invalid ports are rejected before Playwright starts. This supports local ADB port forwarding without exposing a remote browser-control endpoint.
- Added a dedicated GitHub Actions browser-smoke job that launches headless Linux Chromium with CDP and exercises real navigation, typing, click, scroll, screenshot, mutation confirmation and session cleanup. Android Chrome/Termux ADB integration remains unverified.
- Added an optional Termux Wireless ADB bridge for Android Chrome: localhost-only pairing/status/connect/disconnect APIs and Browser workspace controls, private IPv4 target validation, pairing code passed only through subprocess stdin, bounded ADB commands, Chrome launch, fixed CDP port forwarding and `/json/version` verification.
- Added a lightweight direct Native CDP client for the Android ADB path using the optional Apache-2.0 `websocket-client` dependency. It avoids Playwright Python's bundled Node runtime, creates isolated Chrome tabs, extracts DOM text/links/fields, navigates, clicks, fills non-sensitive text fields, scrolls and captures screenshots. CDP Fetch request interception applies the existing public-URL policy to page requests and redirects. Playwright remains the desktop backend. Native CDP is experimental until real Termux/Android device validation passes.
- Test real navigation, click, typing, scrolling, screenshot, browser context isolation, cleanup and cancellation.
- Do not install browser binaries or heavyweight packages in the default Termux requirements.

### Phase 3 — autonomous task execution (in progress)
- Connected the existing planner's open/read/follow-link tools to the selected Playwright/CDP backend when configured.
- Keep the Agent non-submitting by default: public text-field filling requires an explicit request; public form submission requires an explicit request plus a separate run-bound Approve/Reject decision that displays the exact destination and method. Login, password, OTP, payment, purchase, transfer and other high-risk forms remain blocked.
- Added asynchronous Agent run startup and SQLite-backed live step progress via `POST /api/agent/start` and `GET /api/agent/history/{run_id}`; the Agent workspace polls and renders steps while work continues. The existing synchronous `/api/agent/run` remains available for compatibility.
- Added one bounded retry for transient public page-read timeouts, connection failures and upstream 502/503/504 errors; 429 rate limits and policy/client errors are deliberately not retried, and retry attempts are reported as Agent steps.
- Added cooperative cancellation for background Agent runs via `POST /api/agent/history/{run_id}/cancel` and a Cancel control in the Agent workspace; cancellation checks run between hybrid planner turns/tool calls, search/recovery stages, page batches and final synthesis. Completed findings are retained. Active HTTP/CDP calls are not force-killed and must finish or time out.
- Added resume from saved findings for cancelled/partial/failed runs via `POST /api/agent/history/{run_id}/resume`; previously collected source URLs are skipped and the Agent workspace exposes a Resume control for cancelled/partial runs.
- Findings are now checkpointed into SQLite after each successful page read. On server startup, stale `running` records are recovered as `partial` when evidence exists or `failed` when none exists; expired approval requests are discarded. The Agent workspace lists recent runs so a recovered task can be resumed after a page/server restart. This remains a findings-level checkpoint, not a full browser DOM/session snapshot.
- Added a human-approval gate for public form submission: the server requires explicit submit intent in the user's task, then pauses and persists the exact page/action URL, method and submit label while waiting for a run-bound, localhost-only Approve/Reject action. Approval is revalidated immediately before submit; cancellation, timeout, rejection, server restart or missing approval cannot submit. Login/password/OTP/payment/purchase/transfer/high-risk forms are blocked.
- Mutating actions are gated: direct Interactive browser controls request confirmation for risky clicks/typing, and Agent form submission requires an explicit request plus a separate run-bound localhost Approve/Reject decision. The legacy Local HTTP form endpoint also requires a localhost request with `confirmed: true` and blocks sensitive/high-risk forms.
- Durable findings checkpoints and restart recovery are implemented. Full DOM/browser-session restoration across process restarts is intentionally not used: expired sessions and stale approvals are discarded, then Resume reopens sources and reuses safe saved evidence.
- Verify source-backed extraction and comparisons with deterministic fixtures.

### Phase 4 — TinyFish-like workflows
- Research reports, structured extraction/comparison, CSV export and source provenance are implemented in the existing Agent workspaces.
- Added durable read-only scheduled web monitoring using SLN's public search adapters, SQLite snapshots, atomic job leases, change detection, pause/resume/delete controls and a mobile UI. It checks public search-result changes rather than authenticated page DOM changes; it is not a full TinyMonitor clone.
- Added a schema-driven Dataset Builder with durable job history, up to 12 requested fields and four source rows per job. It reuses the existing structured-comparison evidence validator, leaves unsupported cells blank, supports cancellation/restart reconciliation and CSV export with spreadsheet formula-injection protection. Jobs are localhost-only, limited to two concurrent jobs and retain up to 100 terminal records. Users can choose SLN Local HTTP or a configured SLN Interactive CDP backend.
- Current limitation: schema extraction requires an optional OpenAI/Gemini provider key; without one, SLN can collect sources but cannot promise arbitrary structured field extraction. Multi-batch collection beyond four sources and export history remain future work.

### Phase 5 — security and release
- Harden DNS rebinding/SSRF protections and redirect handling.
- Add session ownership, expiry, rate limits, secret redaction and audit logs.
- Run the full CI matrix and separate real-device/browser smoke tests.
- Release only capabilities that passed their stated acceptance tests.

**Definition of done:** a feature is not complete because a dropdown or endpoint exists. It is complete only when the selected backend really performs the action, reports its capability, handles failures safely, has regression tests, and the UI does not advertise unsupported behavior.
