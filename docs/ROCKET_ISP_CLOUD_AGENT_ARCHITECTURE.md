# SLN Browser — Rocket ISP Cloud Agent Architecture

Status: implementation proposal on an isolated feature branch; not deployed.

## Objective
Turn SLN Browser into the reusable browser automation layer for the Rocket ISP Ecosystem:
1. Cloud-hosted agent callable by an authorized assistant/integration for read-only ISP-panel inspection, API/network observation, GitHub and Render checks, evidence capture, and comparison.
2. User-facing browser workspace reachable from different devices and apps.
3. Optional private device bridge for Android Chrome. Device control must be explicitly user-authorized; never expose unauthenticated public debugging ports.

## Critical distinction
A public Render URL alone does not make this service callable by ChatGPT. Assistant-side use requires a supported authenticated connector/MCP integration exposing narrowly scoped tools (start task, inspect task, fetch evidence, stop task). This is a separate deliverable and must be verified before claiming assistant-side operation.

## Proposed topology
- Public web/API: Render HTTPS service.
- Authentication: OIDC/OAuth authorization-code flow for human UI; short-lived scoped bearer tokens for machine/MCP clients. No shared static admin password.
- Browser workers: isolated Playwright/Chromium workers, one context per task, bounded concurrency, strict egress policy.
- Task API: asynchronous job queue with task state, audit log, screenshots/DOM/network evidence and redacted artifacts.
- Persistent store: managed PostgreSQL for task metadata; object storage for bounded artifacts. No secrets or subscriber personal data in logs/artifacts unless explicitly required and access-controlled.
- Optional Android bridge: outbound-only authenticated WebSocket from Termux to cloud; no public ADB/CDP port or inbound phone port-forwarding. User can revoke pairing.
- ChatGPT integration: MCP server or approved custom connector with narrowly scoped browser start/get/evidence/cancel tools and per-user scoped credentials.

## Security requirements (release blockers)
- Replace localhost-as-authentication assumptions with real authentication and per-route authorization.
- Default deny private, loopback, link-local, metadata, RFC1918 and internal network destinations; revalidate redirects and resolved IPs to prevent SSRF/DNS rebinding.
- Allowlist Rocket ISP domains and explicitly approved GitHub/Render domains for project workflows.
- No arbitrary shell, code execution, JavaScript injection, unrestricted downloads, or public CDP/ADB endpoints.
- Read-only by default. Form submission, Sync Clients & Servers, account changes, billing actions, deployments, merges and releases require separate explicit approval; excluded from initial cloud agent.
- Login/session material encrypted and isolated per user, never logged or returned to the model. User signs in directly; never request passwords or cookies in chat.
- Rate limits, task quotas, concurrency caps, CSRF protection, secure cookies, CORS allowlist, security headers, audit logs, retention/deletion controls and abuse monitoring.
- No TinyFish wallet or paid service dependency.

## Rocket ISP workflow policy
- Cloud Connect remains the sole subscriber source of truth.
- Subscriber count comes from /MACResellerClient/Index; expected baseline is 52. Never replace a valid snapshot with an empty/incomplete response.
- Separate Client List, Client Monitor, Billing and Billing List evidence. Do not infer endpoint mapping without captured request/response evidence.
- Do not trigger Sync Clients & Servers or other state-changing actions.
- Do not claim ping/traffic are live telemetry without verified source and timestamp.
- Keep application repository and sln247/rocket-isp-project-context separate. Context updates exclude secrets and customer personal data.

## Delivery sequence
1. Threat-model and audit existing endpoints; enumerate localhost-only and state-changing routes.
2. Add auth/authorization middleware and tests; add safe URL/redirect/DNS egress validation.
3. Split public read-only API from privileged device bridge and approval-gated actions.
4. Add task queue, evidence storage, retention controls and operational health checks.
5. Add MCP/custom-connector server and test it from the actual assistant integration. A generic REST endpoint is not assistant integration.
6. Deploy to Render only after security tests pass; use free tier if supported and adequate. Never upgrade or top up without user approval.
7. Add outbound-only Android bridge and cross-device UI after cloud core is secure.
8. Verify end-to-end using a public test page first, then Rocket ISP in read-only mode with user-operated sign-in.

## Current known limitations
- Existing SLN Browser is a FastAPI search and agent starter with local HTML browser engine, optional Playwright/CDP and experimental Android ADB pairing.
- Dataset, Monitor and Android pairing APIs are localhost-only because there is no user-account system.
- Existing README describes the app as not yet a full browser engine; do not market it as a general-purpose remote browser until worker and device-bridge behavior is implemented and tested.
- Render currently has no SLN Browser service in the inspected workspace.
- No deployment has been created. This branch does not alter main or production.

## Implementation status — 2026-12-31

### Completed on `feat/rocket-isp-cloud-agent`
- Added a cloud-mode API authentication middleware in `server.py`.
- When `SLN_CLOUD_MODE=1` (also accepts `true` / `yes`), every `/api/*` route except the non-sensitive `/api/health` probe requires an `Authorization: Bearer` token.
- Token comparison uses `secrets.compare_digest`.
- Cloud mode fails closed with HTTP 503 if `SLN_API_TOKEN` is absent or shorter than 32 characters.
- Local development remains unchanged when cloud mode is disabled.
- Added `SLN_CLOUD_MODE` and `SLN_API_TOKEN` examples to `.env.example`.
- Added focused middleware regression tests in `tests/test_cloud_api_auth.py`.

### Not yet completed / not yet verified
- The bearer token is a temporary single-service credential, not per-user OAuth/OIDC or scoped MCP authorization.
- No cloud deployment has been made and no secrets have been configured.
- No live ChatGPT custom connector/MCP registration has been performed.
- The existing UI does not yet provide a secure login/token lifecycle for cross-device users.
- DNS rebinding and browser-navigation redirect protections still require dedicated adversarial tests; existing URL validation is present in browser engines but is not a substitute for those tests.
- Android ADB/CDP remains a private device-bridge feature and must not be exposed as a public network listener.

### Verification gate
Before any deployment: run the complete unit suite and browser smoke suite, review the PR diff, add cloud-mode integration tests, verify no API route bypasses the middleware, and implement user identity/session management. Do not deploy this interim bearer-token build as the final public service.


## Security implementation update — 2026-12-31

### Cloud-mode egress boundary
- `validate_public_url` now enforces an exact hostname allowlist whenever `SLN_CLOUD_MODE` is enabled.
- Default allowlist: Rocket ISP panel, GitHub API/repository hosts, and Render dashboard/service hostnames.
- Operators may replace the list using `SLN_BROWSER_ALLOWED_HOSTS`; wildcard entries are ignored and are not supported.
- Cloud mode permits only standard HTTP/HTTPS ports (80/443).
- Every DNS answer is checked; if any resolved address is non-global (including private, loopback, link-local or reserved), navigation is rejected.
- Existing HTTP redirect handling validates every redirect destination; Playwright request routing and Native CDP Fetch interception call the same URL validator for page and subresource requests.
- Cloud bearer authentication now protects the workspace, static assets, API, and docs; only `/api/health` is exempt. This intentionally means the browser UI remains inaccessible until a proper user login/session flow is implemented.

### Added regression coverage
- Exact allowed host accepted.
- Non-allowlisted hostname rejected before DNS lookup.
- Nonstandard port rejected.
- Mixed public/private DNS answers rejected.
- Unlisted IP literal and wildcard allowlist rejected.
- Malformed URL rejected.
- Local mode still permits normal public-web navigation.
- Cloud authentication tests now also cover the root workspace, static UI and API docs.

### Remaining security caveat
DNS validation is repeated for each navigation/request and exact cloud hostname allowlisting substantially reduces SSRF exposure, but application-level DNS checks alone do not cryptographically pin the resolved IP to the subsequent Chromium/requests socket connection. A hardened deployment still requires an enforced outbound network policy/egress proxy that blocks private, loopback, link-local and cloud-metadata ranges at connection time. Do not treat this branch as ready for public deployment until that control and per-user authentication are implemented and tested.

## Read-only MCP service implementation — 2026-12-31

- Added `mcp_server.py`, a separate Streamable HTTP MCP service using the official MCP Python SDK 2.x.
- Exposed only three read-only tools: `browser_open`, `browser_snapshot`, and `browser_close`.
- The MCP tool surface does not expose form submission, JavaScript execution, shell access, CDP, ADB, billing, ISP sync, GitHub writes, Render deployment, merge, or release actions.
- Browser evidence is bounded (page text capped at 12,000 characters and links capped at 50); form values are omitted from MCP results.
- Added a fail-closed bearer-token ASGI guard. Missing/weak `SLN_MCP_TOKEN` returns 503; missing/invalid credentials return 401. The unauthenticated `/health` endpoint reveals only service status.
- Added MCP Host-header allowlisting through `SLN_MCP_ALLOWED_HOSTS`; default is loopback-only. Public deployment must explicitly set the exact public hostname.
- Added `mcp>=2.4.1,<3` to the runtime dependencies and a focused auth/evidence boundary test file.

### Important limits
- This first MCP layer uses one service bearer token, not user-specific OAuth 2.1. Treat it as a private single-owner integration only; do not distribute the token.
- The MCP browser tools currently use the HTTP HTML/PDF/DOCX engine. They do not yet provide a persistent authenticated Chromium workspace or user login/session handoff.
- ChatGPT custom MCP servers support Streamable HTTP and static bearer authentication, but connecting the service requires the user to create a custom MCP connection in ChatGPT. This repository cannot register the connector inside the user's ChatGPT account. Availability and creation permissions depend on the ChatGPT plan/workspace.
- The service has not been deployed and has not been tested from ChatGPT. Do not claim TinyFish replacement or cross-device cloud browser availability yet.
- The DNS check is still a preflight check. A production deployment needs a connection-time egress proxy/firewall to block private, loopback, link-local, reserved and metadata IP ranges, eliminating the DNS re-resolution race.


## MCP implementation update — 2026-12-31

- Added `mcp_server.py` as a separate ASGI service using the official MCP Python SDK 2.x and Streamable HTTP at `/mcp`.
- Added three read-only tools: `browser_open`, `browser_snapshot`, and `browser_close`.
- Added dedicated `SLN_MCP_TOKEN` bearer authentication (minimum 32 characters) and a separate exact Host allowlist via `SLN_MCP_ALLOWED_HOSTS`.
- Added SDK DNS-rebinding/Host protection. In cloud mode an empty MCP Host allowlist rejects all MCP connections.
- Added optional dependency file `requirements-mcp.txt`.
- Added setup guide `docs/MCP_CONNECTOR_SETUP.md`.
- Added CI job `mcp-unit` covering cloud API auth, SSRF/egress and MCP contract tests.
- Latest verified MCP job ran 24 cloud/MCP tests successfully, including an in-process official MCP Client round trip for `tools/list` and all three `tools/call` operations.
- Latest full CI run also passed Python 3.11, 3.12, 3.13 and 3.14 unit-test jobs; Chromium/CDP browser-smoke was still in progress at the time of this note.

### Remaining blockers
- No actual HTTPS MCP endpoint exists yet; no Render deployment or secret configuration was made.
- No ChatGPT custom MCP app has been created or connected. ChatGPT setup is user/workspace-policy dependent and must be done from the supported ChatGPT web UI after deployment.
- Static bearer tokens are interim single-principal credentials; per-user OAuth and session ownership remain required for cross-device multi-user access.
- The MCP tools currently use the HTTP/HTML/PDF/DOCX reader and do not execute JavaScript or control an authenticated ISP browser profile.
- Exact hostname allowlisting plus DNS-answer checks reduce SSRF risk but do not pin the actual socket destination. Enforced egress proxy/network policy remains mandatory before public deployment.
