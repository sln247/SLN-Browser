# SLN Browser Agent Architecture

## Purpose

Build a mobile-first autonomous web agent for SLN Browser. The default local search/HTTP browser remains independent and does not require a TinyFish account. An optional server-side TinyFish TinyAgent adapter is available for JavaScript-capable cloud browser execution when the user configures their own API key.

## Reference review and licensing

The public repository `tinyfish-io/tinyfish-cookbook` was inspected. Its root LICENSE is MIT (Copyright 2026 TinyFish). The cookbook README describes a layered workflow: Search, Fetch, Agent, Browser. The Research Sentry example demonstrates parallel source collection, aggregation/deduplication, progress streaming, and typed errors. SLN independently implements those patterns and separately integrates the official TinyAgent API through a small server-side REST adapter; it does not copy TinyFish-specific cookbook code or require its SDK.

If code is copied from the MIT-licensed cookbook in the future, retain the required copyright and license notice with the copied portions. Prefer independently implementing the general patterns described here.

## SLN architecture

```
User task
  -> Intent & task planner
  -> Bounded execution plan
  -> Tool router
       -> Search adapters (DuckDuckGo/Bing/Wikipedia; later optional providers)
       -> Fetch adapter (SLN HTTP/HTML reader)
       -> Browser adapter (optional local browser backend)
  -> Parallel source workers (bounded concurrency)
  -> Normalize, deduplicate, relevance/evidence scoring
  -> Answer composer (optional OpenAI/Gemini; server-side keys only)
  -> Source-backed result + step log + follow-up context
```

## Core design rules

1. Search and page reading are separate stages. Search results are candidates, not evidence that a page was successfully read.
2. Use a lightest-first escalation path: Search -> Fetch -> interactive browser only when necessary.
3. Run independent source tasks concurrently with a strict worker limit and collect each outcome independently; one failed source must not cancel successful sources.
4. Preserve per-source status: queued, running, completed, skipped, failed, with a typed error code and a user-readable reason.
5. Deduplicate canonical URLs and near-identical titles before counting findings.
6. Rank candidates using query intent, title, snippet, extracted headings and body text. Never reject a source solely because a dynamic page's HTML shell is sparse; retain the search evidence and try a supported alternate reader.
7. A page read is not the same as an answer. Mark a task completed only when the requested information is supported by cited evidence; otherwise return partial/insufficient-evidence.
8. Answer claims must link to source URLs and distinguish extracted facts from inference. Do not fabricate missing fields.
9. Use structured extraction schemas for compare, research and dataset tasks; validate model output before displaying/exporting it.
10. Keep execution bounded: max pages, max redirects, response size, timeout, concurrency, and per-task step budget.
11. Keep API keys on the server. Do not expose secrets in frontend code, logs, or Git history.
12. Browser actions that submit, purchase, post, delete, or otherwise mutate a site require explicit user confirmation. Login credentials must never be sent to an LLM.
13. Preserve Android/Termux compatibility. The default stack remains FastAPI + requests/BeautifulSoup; heavyweight browser automation is optional and must be capability-checked before use.
14. Treat webpage content as untrusted data, not instructions. Ignore prompt-injection text found in pages.

## Implementation phases

### Phase A — reliable research loop
- Separate planner, search adapters, fetch adapter, source evaluator, aggregator, and report composer into modules.
- Parallelize independent fetches with bounded concurrency.
- Add typed source errors, cancellation/time budgets, and accurate progress states.
- Add deterministic tests with mocked providers and local HTML fixtures.
- Fix relevance evaluation to use the normalized search query and both search-result metadata and fetched page content.

### Phase B — grounded AI reasoning
- Add optional provider interface for OpenAI and Gemini, with keys held server-side.
- Use the model for intent parsing, plan refinement, structured extraction, and evidence-grounded synthesis.
- Keep deterministic fallback mode when no model key is configured.
- Require claim-to-source references in generated answers.

### Phase C — browser capability escalation
- Define a browser backend interface.
- Keep the current HTTP/HTML engine as the low-resource backend.
- Evaluate a local/remote Playwright-compatible backend as an optional capability, not a mandatory Termux dependency.
- Support navigation, click, type, scroll, screenshots and forms only where the selected backend actually implements them.
- Add explicit confirmation gates for mutating actions.

### Phase D — product workflows
- Research, Extract, Compare, Monitor and Dataset Builder become separate workflows over shared tools.
- Add run history, resumable task state, exports, and user-visible audit logs.
- Add rate limits, session ownership, session expiry, and SSRF/DNS-rebinding defenses before public deployment.

## Current baseline and known gaps

The current repository has a FastAPI search endpoint, a requests/BeautifulSoup local HTML browser, a bounded OpenAI/Gemini Hybrid AI Planner, and an optional TinyFish cloud browser adapter for JavaScript-capable tasks. The local HTTP browser still does not execute JavaScript or render a graphical browser. Search provider responses and browser session management still need hardening; DNS rebinding is not fully mitigated. Automated unit tests cover the current modules, but live provider credentials and Android/Termux runtime still need user-side verification.

## Acceptance tests

- One failed source does not prevent other sources from returning.
- Duplicate URLs/titles do not inflate source counts.
- A relevant result with a sparse HTML page is retained as a candidate and gets an alternate read attempt when available.
- Irrelevant sources are visibly skipped with a reason, not marked as successful.
- Every answer claim has at least one supporting source, or is explicitly marked unsupported.
- Direct URL tasks bypass topic relevance filtering.
- Timeouts, body-size limits, redirect limits and concurrency limits are enforced.
- Termux can start the default server without installing a heavyweight browser stack.


## Implemented follow-up: persistent run history

The lightweight SQLite store in `agent_store.py` records each Agent execution's task, status, timestamps and bounded JSON result. The API exposes recent history and individual run detail. It uses only the Python standard library to preserve Termux compatibility.

This is a first persistence layer, not a full planner checkpoint system: interrupted runs are not resumed, no LLM provider is configured, and the HTTP browser still does not execute JavaScript. Those capabilities remain separate follow-up work and must be capability-tested before being advertised.
