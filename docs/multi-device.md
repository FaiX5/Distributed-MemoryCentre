# Multi-device setup

The Memory Core is a single shared service. Each agent/device keeps local state
and connects to the core. There is no requirement to centralize `state.db`.

## 1. Provision the core

On the core host:

1. Create the data directories and vault (e.g. `/srv/memory/Obsidian`).
2. Create a token file with `0600` permissions, one per client if possible.
3. Set the required environment paths (see root README).
4. Start the consolidated gateway on localhost or a private interface, behind TLS.
5. Verify `memory_status` and a lexical search before installing clients.

Core host requirements: persistent disk for the vault/DBs, backups for the vault
and ledger, and a stable hostname/IP. The semantic DB is rebuilt from the vault
only if you choose to; treat it as derived data but back it up anyway.

## 2. Provision each agent/device

For each client:

- Choose an identity (e.g. `optimusprime`, `agent-b`, `laptop-fai`). The core
  namespaces sessions by `(agent_id, session_id)`; IDs must be unique per agent.
- Install the Hermes plugin if the client is Hermes, or configure any MCP client.
- Set `MEMORY_CENTER_REMOTE_URL` and `MEMORY_CENTER_REMOTE_TOKEN_FILE` for the
  Hermes plugin, or the MCP endpoint/token for direct clients.
- Keep the local `state.db` local. Do not copy it to the core.
- Run the session uploader on a timer (e.g. every 5 minutes) for that device.

Per-client tokens reduce blast radius. If your client only supports a shared
token, restrict the network and rotate on suspicion.

## 3. Network and transport

- Preferred: private network (LAN, WireGuard, Tailscale) plus TLS.
- If exposing beyond a private network, use a reverse proxy with TLS and strong
  auth; do not rely on the gateway allowlist alone.
- The gateway allowlist covers LAN/private/loopback ranges. Add your client
  range deliberately; do not open it to the public internet.
- MCP streamable HTTP and the HTTP API both require the bearer token for memory
  operations. Model tools may have different exposure depending on the gateway;
  secure the endpoint as a whole.

## 4. Session upload

The uploader (`clients/sync_recent_sessions.py`) is deliberately incremental:

- It reads the local `state.db` read-only.
- It selects sessions after a conservative floor (or all new sessions).
- It sends messages in batches after the checkpointed ID.
- It advances the checkpoint only after the core acknowledges the exact last ID.
- It scrubs/redacts content and omits tool output.

Run it per profile/agent. A single legacy session that the core rejects can be
skipped without blocking the rest; log the failure and review it separately.

## 5. Retrieval and memory writes

- Agents can call `memory_search` / `semantic_search` explicitly.
- The Hermes plugin can inject bounded pre-LLM recall automatically when enabled;
  this is a convenience, not a requirement.
- Writes create vault notes and ledger versions; indexing may lag by the interval
  of the index job/write path. Direct MCP `memory_save` is indexed on write when
  configured; routine-written vault files are picked up by the index scan.
- For cross-device consistency, treat the core as the source of truth. Devices do
  not need to see every note immediately; retrieval is live against the core.

## 6. Backups and recovery

Back up, at minimum:

- The vault (Markdown).
- The ledger SQLite (with `-wal`/`-shm` handled consistently).
- The index manifest and, if you rely on it, the lexical/semantic databases.
- Token/secrets via your secret manager (not in the repo).

Restore order: start the core with the restored paths, verify `memory_status`,
then run a bounded index/verification pass. Do not point multiple cores at the
same ledger/vault; the layer assumes one active core per namespace.

## 7. Scaling notes

- One core is the design target for a namespace. Multiple cores require
  partitioning/namespace design and are not covered here.
- Lexical search is SQLite/FTS and scales to moderate vault sizes; very large
  vaults need measurement and possibly a different search backend.
- Semantic indexing depends on embedder throughput and vector DB size; index
  incrementally and monitor.
- Session upload volume is proportional to message count; batch and schedule off-peak.