# Architecture

## Components

**Memory Core (server)**

- `consolidated_gateway.py` — composes the model MCP server and the Memory Center
  MCP app, mounts the Memory Center HTTP API/dashboard, and enforces bearer auth
  for memory tools plus a client allowlist.
- `central_backend.py` — builds the Memory Center configuration from explicit
  environment paths and exposes the central backend/MCP tools.
- `memory_center/` — ledger, vault, indexes, extraction, projects, secrets,
  redaction, remote client, and the central tool implementations.
- `dashboard/plugin_api.py` — read-only dashboard routes and a narrow POST tool
  whitelist matching the plugin's non-secret tools.
- `megamind_servers/mcp_tools_server.py` — model tools (chat/embed/transcribe/
  synth/ocr) that the Memory Core MCP app composes with.

**Clients**

- Hermes plugin (`plugin/`) — tool surface and hooks. In remote mode it forwards
  non-secret tools to the core HTTP API and uses remote recall; it has no local
  memory fallback.
- Any MCP client — connects to `/mcp` with a bearer token.
- Session uploader — reads a local `state.db` read-only and uploads incremental
  messages to the core.

## Data model

- **Vault** — Markdown memory notes with YAML frontmatter (id, type, title,
  status, project, confidence, tags, timestamps, content hash). Versions are
  appended in the ledger.
- **Ledger** — SQLite: sources, versions, quarantine, extraction jobs/results,
  checkpoints, archive index/archive jobs, project data, and metadata.
- **Lexical index** — SQLite FTS over vault memory text (and optionally
  transcripts). Fast keyword retrieval.
- **Semantic index** — SQLite table of chunks with embeddings; optional, requires
  an embedding backend and 768 dimensions (configurable in code but validated in
  deployments).
- **Session archives** — uploaded transcripts rendered under
  `Sessions/<agent>/<session>.md` with summary companions and sidecar metadata.
  Uploads are incremental and idempotent; the core acknowledges the last message
  ID only after the transcript, ledger row, and metadata persist.
- **Projects** — project records, milestones, decisions, and search.

## Flows

1. **Save** — client calls `memory_save` (MCP) or the plugin's
   `memory_write` (HTTP bridge). The core writes the vault note, records a
   ledger version/entry, and (if configured) queues/indexes it. Indexing is
   resource-gated and bounded; it never rewrites unchanged content.
2. **Session upload** — uploader reads local `state.db` read-only, sends messages
   after the checkpointed ID, scrubs/redacts, and the core persists the archive,
   ledger rows, and transcript index. Checkpoint advances only on acknowledgement.
   The source device keeps its `state.db`.
3. **Extraction** (opt-in) — the core reads uploaded user turns (not local
   `state.db`), produces candidate facts, merges/dedupes against the ledger, and
   writes memory notes. Bounded by `max_items` and resource gates.
4. **Index** — a bounded drain/scan processes queued new/modified notes. It
   hashes files, embeds only changes, and updates the manifest. No full reindex
   is triggered by a path change when hashes match.
5. **Retrieve** — `memory_search` is lexical and never loads the embedder.
   `semantic_search` is explicit and uses the vector index. Results include paths
   and snippets; automatic recall is bounded and config-gated.

## Consistency and safety

- Uploads are append-only by message ID; conflicting IDs, out-of-order backfills,
  and acknowledgement mismatches fail visibly rather than silently merging.
- Retries are idempotent; the checkpoint advances only after exact acknowledgement.
- Ledger versions are append-only; deletion is a versioned soft archive and is
  disabled by default.
- Indexing uses content hashes and a manifest fingerprint; changing paths does
  not force a full reindex when hashes match.
- Resource gates (memory/load) can pause indexing; failures are surfaced, not
  silently retried forever.

## Deliberate boundaries

- Central `state.db` is not used; each device keeps its own.
- Tool output is omitted from session uploads.
- The HTTP API exposes a narrow POST tool whitelist; secret tools and arbitrary
  method names are not proxied.
- The dashboard is read-only; writes go through MCP/tool APIs.