# Distributed Memory Layer — Memory Server

Persistent, versioned memory for multiple AI agents and devices, centred on one
Memory Server. Agents and devices keep their local conversation state; the server
owns the shared memory vault, lifecycle ledger, lexical index, optional semantic
index, project records, and session transcripts. Any MCP client or Hermes agent
can read and write the same memory.

## Memory Server

The `server/` directory is the Memory Server: one core process exposing MCP `/mcp`
and HTTP `/memory-center/api`, backed by the vault, ledger, and indexes.
`server/deploy/` contains the maintenance script and a system unit. Agents and
devices are clients; they do not run the core.

This repo packages:

- `plugin/` — the Hermes Memory Center plugin (agent-side tools, hooks, remote mode).
- `server/` — the Memory Server HTTP/MCP core (consolidated gateway, central
  backend, memory library, dashboard router, model MCP server, deploy references).
- `clients/` — MCP client examples and the incremental session uploader.
- `docs/` — architecture, multi-device setup, tool reference, security.

## Architecture

```
 Device / Agent A                 Device / Agent B
 local state.db                   local state.db
      │ session upload                 │ session upload
      │ HTTP (bearer)                  │ HTTP (bearer)
      └────────────┬───────────────────┘
                   ▼
        ┌───────────────────────────┐
        │  Memory Core (one host)   │
        │  MCP /mcp  (memory tools)│
        │  HTTP /memory-center/api  │
        │  dashboard (read-only)    │
        └────────────┬──────────────┘
                     │
     ┌───────────────┼───────────────┬──────────────┐
     ▼               ▼               ▼              ▼
  Vault          Ledger          Lexical index   Semantic index
 (Markdown)   (SQLite)         (FTS/keyword)    (vectors, optional)
                                              
  Projects DB ── transcripts/archives (Sessions/<agent>/)
```

Write path: `memory_write` → vault note + ledger version/entry → optional index
(lexical and, with an embedder, semantic) → retrieval by any client.

Session path: local `state.db` → incremental upload → central archive transcript
→ optional extraction → memory notes → optional indexing.

Retrieval path: `memory_search` (lexical) or `semantic_search` (dense) → core
index/vault → results. The MCP endpoint and the HTTP tool bridge expose the same
core data.

## Repository layout

```
plugin/                  Hermes plugin (plugin.yaml, memory_center/, dashboard/, tests)
server/                  Memory Server: gateway, central backend, library, dashboard, model MCP, deploy/
clients/                 MCP client example, session uploader, README
docs/                    architecture, multi-device, MCP tools, security
examples/                example plugin configuration
```

## Quick start — Memory Core

Requirements: Python 3.10+, a virtualenv, and the MCP/Starlette/uvicorn stack.
Semantic indexing additionally needs an embedding endpoint and a 768-dimensional
vector database; lexical retrieval does not.

```bash
cd server
python3 -m venv .venv
. .venv/bin/activate
pip install mcp starlette uvicorn httpx
# optional, for semantic indexing:
# pip install -r requirements-optional.txt   (if provided by your deployment)
```

Set the required paths and a token file (never commit the token):

```bash
export MEMORY_CENTER_VAULT=/srv/memory/Obsidian
export MEMORY_CENTER_LEDGER=/srv/memory/memory-center/ledger.sqlite3
export MEMORY_CENTER_RAG_DB=/srv/memory/local-rag/memory.db
export MEMORY_CENTER_PROJECTS_DB=/srv/memory/memory-center/projects.sqlite3
export MEMORY_CENTER_INDEX_MANIFEST=/srv/memory/memory-center/localrag-vault-index.json
export MEMORY_CENTER_SEMANTIC_DB=/srv/memory/local-rag/memory-semantic.db
export MEMORY_CENTER_INDEX_URL=http://127.0.0.1:8082   # optional embedder
export MEMORY_CENTER_TOKEN_FILE=/etc/memory-center/token
chmod 600 /etc/memory-center/token
```

Run the consolidated gateway (MCP + Memory Center HTTP + dashboard):

```bash
PYTHONPATH=. python -m uvicorn consolidated_gateway:app \
  --host 127.0.0.1 --port 8090 --no-access-log
```

Put it behind TLS/reverse proxy for any non-local network. The gateway expects
explicit paths; it does not fall back to old locations. See
`server/README.md` and `docs/security.md`.

A systemd example is in `server/systemd/memory-core.service.example`, and the
maintenance script plus deployment notes are in `server/deploy/`.

## Quick start — Hermes agent

Install the `plugin/` directory as the Hermes `memory_center` plugin (or use the
published Memory Center plugin package), then point it at the core in remote mode:

```yaml
plugins:
  entries:
    memory_center:
      enabled: true
      settings:
        enabled: true
        vault_root: /path/to/Obsidian
        ledger_path: /path/to/memory-center/ledger.sqlite3
        local_rag_db: /path/to/local-rag/memory.db
        projects_db: /path/to/memory-center/projects.sqlite3
        indexer:
          manifest_path: /path/to/memory-center/localrag-vault-index.json
        pre_llm:
          semantic_fallback:
            index_path: /path/to/local-rag/memory-semantic.db
```

The agent itself does not need those local paths in remote mode; they are the
core paths used by tooling. Set the client environment:

```
MEMORY_CENTER_REMOTE_URL=http://memory-core:8090/memory-center
MEMORY_CENTER_REMOTE_TOKEN_FILE=/etc/memory-center/token
```

For direct MCP access from any client, configure the MCP endpoint:

```
URL:    http://memory-core:8090/mcp
Auth:   Authorization: Bearer <token>
```

`clients/mcp-client.example.json` shows a generic client configuration. Memory
tools require the bearer token; protect the whole endpoint with TLS and network
controls.

## Connecting other agents and devices

1. Provision a per-client or shared bearer token (prefer per-client for audit).
2. Allow the client network (LAN, WireGuard/Tailscale, or your private ingress).
3. Configure the client's MCP transport to `/mcp` with the bearer token.
4. For Hermes, install/enable the plugin in remote mode and set the two env vars.
5. Run the session uploader on each device (see `clients/`) on a timer. It reads
   only the local `state.db`, uploads incremental messages, and advances the
   checkpoint only after the core acknowledges the last message ID.

Each device keeps its own `state.db`; the core stores uploaded transcripts and
derived memories. This is what makes memory persistent across agents and devices
without centralizing local conversation databases.

## MCP tools (memory)

- `memory_save` — create/version a memory.
- `memory_read` — read a memory by ID.
- `memory_update` — update a memory (versioned).
- `memory_delete` — versioned soft archive (disabled by default).
- `memory_search` — lexical search.
- `semantic_search` — dense search (requires configured embeddings/index).
- `memory_status` — paths, indexer state, fingerprint.
- `memory_index` — bounded drain/scan of queued new/modified notes.
- `memory_extract` — bounded extraction from uploaded sessions (opt-in).
- `session_upload` — incremental session transcript upload.
- `session_search` — search uploaded transcripts.
- `project_search` — project search.

Model tools (`chat`, `embed`, `transcribe`, `synth`, `ocr`) are also exposed by
the bundled model gateway depending on your deployment.

Full parameter and behaviour notes: `docs/mcp-tools.md`.

## Security

- Bearer token compared in constant time; memory tools reject missing/wrong
  tokens.
- Network allowlist (LAN / private ranges / loopback) at the gateway; use TLS and
  authenticated ingress beyond that.
- Tokens live in a `0600` file or secret store; never in URLs, logs, or git.
- Local `state.db` stays local; only explicit uploads cross the boundary.
- Secret vault and redaction are integrated; tool output is omitted from uploads.
- `memory_delete` is a versioned soft archive and disabled by default.
- Indexing/extraction are resource-gated and opt-in; no unbounded scans.

See `docs/security.md` for the threat model and deployment checklist.

## Status and limitations

- Lexical retrieval works with the vault/ledger alone. Semantic search/indexing
  requires an embedding backend and a compatible 768-d vector database.
- Extraction and indexing are bounded/opt-in; run them on a timer or invoke the
  tools explicitly. The base server does not start an unlimited background worker.
- The bundled `server/fastapi/` package is a compatibility shim for environments
  without FastAPI; use the real FastAPI router if you prefer.
- This is the distributed layer; deploy the core on a host you control and point
  agents/devices at it. Paths and tokens are environment-configured.

## License

MIT. See `LICENSE`. Third-party dependencies (`local_rag`, embedding models, MCP
Python SDK) keep their own licenses and are not vendored.