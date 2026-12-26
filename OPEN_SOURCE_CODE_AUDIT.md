# Open-Source Code Audit for SLN Browser

Audit date: 2026-12-27

This document records source-level inspection of the repositories previously identified for the SLN Browser project, the licenses observed at their current default branches, and what is safe and practical to reuse. This is an engineering review, not a claim that any third-party framework has been integrated into SLN.

## 1. TinyFish: product and API boundary

TinyFish's public documentation describes a hosted product family, not a published source tree for its production browser/agent backend.

| Component | What it provides | SLN decision |
|---|---|---|
| Mako | Hosted web-native model for live workflows | Proprietary hosted component; no source code to embed. |
| TinyAgent | Goal-driven browser task execution, tool orchestration, streamed progress and structured output | Keep as a clearly labeled optional cloud provider. It requires a TinyFish account/API key and metered credits for agent execution. |
| TinyBrowser | Managed Chromium session with a CDP WebSocket endpoint; can be controlled by Playwright/Puppeteer/CDP clients | Use the public protocol as an interoperability reference, not as an open-source engine. |
| TinyFetch | URL fetching, browser rendering and cleaned Markdown/HTML/JSON extraction | Optional external fetch provider; Hobby allowance is free within published limits but requires an API key. |
| TinySearch | Ranked web search results with URLs/snippets | Optional external search provider; Hobby allowance is free within published limits but requires an API key. |
| TinyResearch | Multi-source research and cited brief generation | Optional hosted research product; metered per brief. |
| TinyMonitor | Scheduled/recurring website checks | Product reference for a future SLN monitoring feature. |
| TinySet | Structured dataset generation from web sources | Product reference for a future SLN dataset builder. |
| TinyVault / TinyProfiles / proxies / live preview | Credential vaulting, reusable browser profiles, proxy routing and session observability | These are separate infrastructure capabilities; they are not supplied by the cookbook or a simple CDP connection. |

### Verified API details

- TinyAgent: `POST https://agent.tinyfish.ai/v1/automation/run-sse`; the minimal request contains `url` and `goal`. The existing `tinyfish_agent.py` adapter uses the documented `X-API-Key` header and this SSE endpoint. The adapter does not currently expose every optional profile, proxy, webhook or structured-output setting.
- TinySearch: `GET https://api.search.tinyfish.ai?query=...` with `X-API-Key`.
- TinyFetch: `POST https://api.fetch.tinyfish.ai` with an array of URLs and `X-API-Key`; the API accepts up to 10 URLs per request.
- TinyBrowser: `POST https://api.browser.tinyfish.ai` creates a managed browser session and returns a CDP WebSocket URL; `DELETE https://api.browser.tinyfish.ai/{session_id}` closes it.
- TinySearch and TinyFetch have published Hobby allowances; TinyAgent and TinyBrowser are metered. A single TinyFish key does not make every product free.

The public TinyFish Cookbook repository is MIT-licensed example material. It is not the production source code for TinyAgent, Mako, TinyBrowser or TinyFetch.

## 2. Source repositories inspected

### Browser automation and agent runtime

| Repository | License observed | Source-level findings | SLN decision |
|---|---|---|---|
| [browser-use](https://github.com/browser-use/browser-use) | MIT | Inspected `browser_use/agent/loop.py`, `browser_use/agent/service.py`, `browser_use/browser/browser.py` and `pyproject.toml`. Current 1.0.12 code uses a Pydantic AI loop and a persistent Python REPL. `Browser('chrome')` attaches through Browser-Harness; `Browser('chromium')` launches a separate local browser; cloud mode is a separate hosted service. | Reuse architecture ideas only. The REPL executes arbitrary Python and has a much larger dependency surface than SLN's restricted tool loop. Do not make the full package a Termux core dependency. |
| [browser-harness](https://github.com/browser-use/browser-harness) | MIT | Inspected `SKILL.md`, `pyproject.toml` and `src/browser_harness/daemon.py`. Version 0.1.16 is an alpha CDP daemon with tab/session ownership, an IPC relay and helpers for navigation, DOM, typing, scrolling and screenshots. It depends on `cdp-use`, `fetch-use`, Pillow and websockets; Python 3.11+. | Strong candidate for a future Android/Termux CDP adapter because it uses a Python CDP daemon rather than Playwright's bundled Node driver. Still requires a reachable Chrome remote-debugging endpoint and has not been tested on Android. |
| [smolagents](https://github.com/huggingface/smolagents) | Apache-2.0 | Inspected `src/smolagents/agents.py`, `tools.py`, `memory.py` and `pyproject.toml`. Provides tool schemas/validation, action-step memory, monitoring, step limits and multiple model adapters. Its CodeAgent can execute generated Python code. | Reuse tool validation, bounded steps and structured memory patterns. Keep SLN's browser tools allow-listed; do not expose a general Python executor to website content or untrusted tasks. |
| [LangGraph](https://github.com/langchain-ai/langgraph) | MIT | Inspected `StateGraph` and the Pregel execution/checkpoint implementation. It supports explicit state transitions, retries, interrupts and persistence/checkpoint abstractions. | Useful reference for resumable research workflows. Too large to add as a mandatory Termux dependency; implement a small SLN state machine/checkpoint store first. |
| [Agno](https://github.com/agno-agi/agno) | Apache-2.0 | Inspected the Agent and Workflow implementations. It includes sessions, run events, cancellation, pause/resume, teams and workflow orchestration, with a broad supporting package tree. | Reuse lifecycle/event concepts; do not import the full framework into the low-resource core. |
| [AutoGPT](https://github.com/Significant-Gravitas/AutoGPT) | Mixed: MIT outside `autogpt_platform`; Polyform Shield inside `autogpt_platform` | The root license explicitly distinguishes the Classic agent from the newer platform. | Do not copy platform code. Classic is MIT, but its architecture is broader/heavier than the bounded SLN agent and offers no immediate advantage. |

### Search, crawling and extraction

| Repository | License observed | Source-level findings | SLN decision |
|---|---|---|---|
| [Crawl4AI](https://github.com/unclecode/crawl4ai) | Apache-2.0 | Inspected `crawl4ai/async_webcrawler.py` and `content_scraping_strategy.py`. It provides `AsyncWebCrawler`, `arun`/`arun_many`, browser/run configuration, markdown generation, extraction strategies, caching, dispatchers and proxy configuration. | Useful optional crawling/extraction reference. Its Playwright/browser setup and broader dependency tree are unsuitable for the default Termux install. The repository LICENSE is standard Apache-2.0; preserve notices if ever used. |
| [Firecrawl](https://github.com/firecrawl/firecrawl) | AGPL-3.0 | Inspected repository license and scraper layout. It is a complete scraping service, not a small extraction helper. | Do not copy Firecrawl source into SLN's core without an explicit AGPL compliance decision. It may be run as a separate service or used through its API. |
| [Trafilatura](https://github.com/adbar/trafilatura) | Apache-2.0 | Inspected the Python extraction package and license. It focuses on main-text extraction, metadata and output formats rather than browser control. | Candidate for an optional static-HTML extraction dependency after benchmark against SLN's current parser. |
| [SearXNG](https://github.com/searxng/searxng) | AGPL-3.0 | Inspected repository license and search processor layout. It is a self-hosted metasearch service with multiple engines and request processing. | Use only as a separately deployed search service/API unless SLN explicitly adopts AGPL obligations. Do not copy its server code into the core. |

## 3. What SLN currently implements itself

The current SLN architecture keeps the lightweight path separate from external providers:

- `server.py`: public DuckDuckGo HTML/Lite, Bing RSS, Google News RSS and Wikipedia search adapters. These public interfaces can rate-limit or change; no paid search key is mandatory.
- `browser_engine.py`: lightweight HTTP/HTML plus supported document extraction. It does not execute page JavaScript or control a real browser viewport.
- `agent_hybrid.py`: bounded OpenAI/Gemini tool-calling loop with explicit tool schemas, page limits, evidence limits and a read-only policy. Without an optional model key, the deterministic SLN rule agent remains available.
- `tinyfish_agent.py`: separate official TinyAgent SSE API adapter. It does not turn SLN Local into TinyFish and requires the user's TinyFish key/credits when selected.
- `playwright_backend.py`: SLN-authored optional Playwright/CDP adapter. It creates isolated contexts, validates public URLs, bounds sessions and screenshots, limits actions, and keeps the CDP endpoint server-side.
- Agent routing: the existing `open_page`, `open_pages`, `click_link` and optional `scroll_page` tools can use the selected SLN Interactive backend. The autonomous agent is currently read-only; form submission and website mutations are not enabled.

The Playwright backend and Agent routing have mocked CI coverage. They have **not** been smoke-tested against a live Chromium CDP endpoint or a real Android/Termux Chrome instance. The configured CDP endpoint is still an external runtime prerequisite.

## 4. Licensing and reuse policy

The SLN-Browser repository currently has no root `LICENSE` file. Until the project owner chooses and adds a project license:

1. Do not copy source files from third-party repositories into SLN.
2. Prefer independent implementations based on public protocols/documentation, or use third-party packages as dependencies after reviewing their licenses and runtime compatibility.
3. If adding MIT/Apache dependencies, preserve required copyright/license notices.
4. Do not embed AGPL-3.0 Firecrawl or SearXNG source without a deliberate compliance decision.
5. Do not copy AutoGPT's Polyform Shield platform code.
6. Keep external TinyFish services clearly labeled; public API availability does not mean the hosted implementation is open source.

## 5. Next implementation priorities

1. Add optional TinySearch and TinyFetch adapters behind explicit settings and the existing server-side TinyFish key. They must be off by default and clearly distinguish free Hobby quotas from metered TinyAgent/TinyBrowser usage.
2. Benchmark Browser-Harness against Playwright for Android/Termux CDP connectivity before choosing a default interactive runtime.
3. Add persistent task state, bounded observe/decide/act/verify cycles, cancellation, progress events and resumable checkpoints.
4. Add safe browser profiles and encrypted credential storage only after an explicit threat model and confirmation UX.
5. Add scheduled monitoring and dataset extraction as separate, bounded workflows.
6. Add screenshot/vision support only when the selected model provider supports image inputs and the privacy boundary is clear.

No third-party agent framework or browser library is being presented as already integrated unless it is explicitly listed in the current dependency files and implementation.
