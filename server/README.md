# Memory Core server

This directory contains the consolidated Memory Core integration: the MCP/HTTP
gateway, central backend, memory library, dashboard router, model MCP server, and
the small FastAPI compatibility shim used where FastAPI is not installed.

## Run

```bash
cd server
python3 -m venv .venv
. .venv/bin/activate
pip install mcp starlette uvicorn httpx
# optional for semantic indexing: install your embedding/vector dependencies
```

Set required environment variables (see the top-level README):

```
MEMORY_CENTER_VAULT
MEMORY_CENTER_LEDGER
MEMORY_CENTER_RAG_DB
MEMORY_CENTER_PROJECTS_DB
MEMORY_CENTER_INDEX_MANIFEST
MEMORY_CENTER_SEMANTIC_DB
MEMORY_CENTER_INDEX_URL       # optional embedder for semantic indexing
MEMORY_CENTER_TOKEN_FILE      # preferred token source
```

Run:

```bash
PYTHONPATH=. python -m uvicorn consolidated_gateway:app \
  --host 127.0.0.1 --port 8090 --no-access-log
```

Put it behind TLS/reverse proxy for remote clients. The gateway expects explicit
paths; it does not fall back to old locations.

## Systemd example

Copy `systemd/megamind-memory-center.service.example` to
/etc/systemd/system/memory-core.service, adjust paths/user, then:

```bash
systemctl daemon-reload
systemctl enable --now memory-core
```

Use an `EnvironmentFile` with `0600` permissions for the token/path secrets.

## Components

- `consolidated_gateway.py` — composes model MCP + Memory Center MCP, mounts the
  HTTP API/dashboard, enforces bearer/allowlist.
- `central_backend.py` — builds config from explicit paths; exposes central tools.
- `memory_center/` — ledger, vault, indexes, extraction, projects, secrets.
- `dashboard/plugin_api.py` — read-only dashboard + narrow POST tool whitelist.
- `megamind_servers/mcp_tools_server.py` — model tools (chat/embed/etc.).
- `fastapi/` — compatibility shim for environments without FastAPI.

## Verification

Start with explicit disposable paths and a test token, then check:

- MCP initialize/list/call for `memory_status`.
- Lexical `memory_search` and, if configured, `semantic_search`.
- `memory_save` → `memory_read` → search round-trip.
- `session_upload` with a synthetic batch; verify acknowledgement and checkpoint.
- Index/extract bounded runs with `max_items`.

Do not point the core at production data until the test round-trips pass.