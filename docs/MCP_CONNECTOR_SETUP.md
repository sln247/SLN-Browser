# SLN Browser — ChatGPT MCP Connector Setup

Status: MCP server implemented on `feat/rocket-isp-cloud-agent`; not deployed or connected to ChatGPT.

## What is exposed

The separate `mcp_server.py` ASGI entry point implements MCP Streamable HTTP at `/mcp` and exposes exactly three read-only tools:

- `browser_open(url)`: open an allowlisted public HTTP(S) page using the existing SLN HTTP browser.
- `browser_snapshot(session_id)`: retrieve the latest bounded page evidence for a session.
- `browser_close(session_id)`: release the session's HTTP connection pool.

The MCP endpoint does not expose form submission, typing, arbitrary clicking, ADB, CDP, shell execution, file access, or arbitrary code execution. It does not execute JavaScript. Browser evidence is capped, form field values are omitted, and page text is untrusted data rather than instructions.

## Local run

1. Install base and optional MCP dependencies:
   `python -m pip install -r requirements.txt -r requirements-mcp.txt`
2. Set a random `SLN_MCP_TOKEN` of at least 32 characters in the process environment. Do not commit it or reuse the general API token.
3. For local development, the MCP transport host allowlist defaults to loopback only.
4. Start:
   `uvicorn mcp_server:app --host 127.0.0.1 --port 8001`
5. Health check: `GET http://127.0.0.1:8001/health`.
6. MCP endpoint: `http://127.0.0.1:8001/mcp` with `Authorization: Bearer <SLN_MCP_TOKEN>`.

## Cloud deployment configuration (not yet deployed)

The MCP service must run as its own process/service, separate from the current workspace API. Configure these environment variables in the hosting provider's secret manager:

- `SLN_CLOUD_MODE=1`
- `SLN_MCP_TOKEN`: a unique random token, minimum 32 characters.
- `SLN_MCP_ALLOWED_HOSTS`: the exact public hostname serving MCP, without scheme or path.
- `SLN_BROWSER_ALLOWED_HOSTS`: exact egress hostnames required by the workflow; no wildcard entries.
- `SLN_API_TOKEN`: separate token for the existing workspace/API service if that service is deployed.

Start command:
`uvicorn mcp_server:app --host 0.0.0.0 --port $PORT`

The MCP SDK Host/Origin guard is explicitly enabled with a hostname allowlist. If the cloud host allowlist is empty, the SDK rejects MCP requests. The bearer middleware fails closed if the MCP token is absent or weak.

## Connect to ChatGPT

Current OpenAI documentation says custom MCP server connections are created from ChatGPT web through Plugins → plus → Add custom MCP server. Enter the public HTTPS endpoint ending in `/mcp`, configure Bearer authentication, review the risk warning, and create the plugin. Then select the installed app in a new chat and test each tool. Availability is plan/workspace-policy dependent; custom server connections are documented for Business and Enterprise/Edu, and are not available from ChatGPT mobile for initial setup.

Official guidance:
- https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt
- https://developers.openai.com/plugins/deploy/connect-chatgpt
- https://github.com/modelcontextprotocol/python-sdk/blob/main/docs/run/asgi.md

ChatGPT custom connector creation cannot be performed from this repository's GitHub or Render tools. It requires an authorized user action in the ChatGPT web UI after a reachable HTTPS endpoint exists. This project has not been connected to ChatGPT yet.

## Verification and deployment gates

Before any public deployment:
1. Run the new `mcp-unit` GitHub Actions job and all existing Python/browser CI jobs.
2. Exercise initialize, tools/list, tools/call, invalid/missing token, invalid Host, oversized input, and session lifecycle with MCP Inspector.
3. Add enforced network egress controls that block private, loopback, link-local, reserved and cloud-metadata ranges at connection time. URL/DNS validation alone does not pin the browser's eventual socket destination.
4. Replace the interim shared bearer token with per-user OAuth or another approved identity/session model before multi-user use.
5. Isolate browser workers and sessions per authenticated principal; add rate limits, retention controls, and audit events.
6. Verify hosting costs and free-tier viability. No paid upgrade without explicit user approval.

No merge, Render deployment, paid service, or production change is authorized by this document.
