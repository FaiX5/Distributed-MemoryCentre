# Security

## Threat model

The core is a shared memory service. Threats include unauthorized clients,
token theft, network eavesdropping, malicious/poisoned memories, secret leakage
through transcripts, and accidental disclosure through search snippets.

## Controls

- **Authentication**: bearer token, constant-time comparison. Memory tools reject
  missing/invalid tokens. Prefer per-client tokens and store them in a `0600`
  file or secret manager.
- **Network**: gateway allowlist for LAN/private/loopback ranges. Use TLS and
  authenticated reverse proxy for remote access. Do not expose the core directly
  to the public internet.
- **Transport**: TLS in production; HSTS at the proxy; secure headers.
- **Secrets**: tokens never in URLs, logs, or git. The token file is
  restricted. Secret vault entries are encrypted/redacted where implemented.
- **Content**: session upload omits tool output and applies redaction/scrubbing.
  Search snippets may still contain sensitive text; treat results as sensitive.
- **Writes**: memory operations are versioned; deletion is a soft archive and
  disabled by default. Extraction/indexing are resource-gated and bounded.
- **Local data**: each device keeps `state.db` local. Only explicit uploads cross
  the boundary. Do not centralize local conversation databases.
- **Audit**: use per-client tokens and log access at the proxy/gateway (without
  tokens or secret content). Track uploads/extractions/errors.

## Deployment checklist

1. Generate a strong token; store outside the repo; `chmod 600`.
2. Bind the gateway to localhost/private IP; reverse-proxy with TLS.
3. Restrict source IPs/networks; allow only client ranges.
4. Set explicit data paths; do not use backup paths as writable destinations.
5. Enable indexing/extraction only when resource and correctness checks pass.
6. Back up vault, ledger, manifest, and indexes; test restore.
7. Review plugin/dashboard exposure and disable unused routes/tools.
8. Rotate tokens on suspicion or client departure.

## Limits

- The gateway allowlist is not a substitute for TLS/auth on untrusted networks.
- Redaction is best-effort; it does not replace not sending secrets in the first
  place.
- Semantic search indexes content; treat the vector DB as sensitive.
- The bundled FastAPI compatibility shim exists for environments without FastAPI;
  audit it if you modify it.
- The model gateway may expose model tools with different auth rules; secure the
  whole `/mcp` endpoint, not only memory tools.