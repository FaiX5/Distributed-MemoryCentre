# MCP and HTTP tool reference

The Memory Core exposes the same memory capabilities through MCP (`/mcp`) and a
narrow HTTP bridge (`/memory-center/api/tools/<name>`). Memory tools require a
bearer token. Model tools are provided by the bundled model gateway and may have
different exposure depending on your deployment.

## MCP memory tools

| Tool | Purpose | Key parameters | Notes |
|---|---|---|---|
| `memory_save` | Create a memory | `memory_type`, `title`, `body`, optional `project`, `source`, `confidence`, `tags` | Writes the vault note and ledger entry; may queue indexing. |
| `memory_read` | Read a memory | `memory_id` | Returns the stored memory/content. |
| `memory_update` | Update a memory | `memory_id` + fields | Versioned; prior versions remain in the ledger. |
| `memory_delete` | Soft archive | `memory_id` | Versioned soft archive; disabled by default. |
| `memory_search` | Lexical search | `query`, `limit` | Never invokes the embedder. Bounded results. |
| `semantic_search` | Dense search | `query`, `limit` | Requires configured embeddings/index; explicit opt-in. |
| `memory_status` | Core/index health | — | Paths, indexer status, fingerprint, worker state. |
| `memory_index` | Bounded index drain/scan | `max_items` | Processes queued new/modified notes; does not blindly reindex everything. |
| `memory_extract` | Bounded extraction | `max_items` | Opt-in extraction from uploaded sessions. |
| `session_upload` | Upload session messages | `agent_id`, `session_id`, `session.title`, `after_message_id`, `messages[]` | Incremental; idempotent; acknowledges last ID. Tool output omitted. |
| `session_search` | Search uploaded transcripts | query/limit per implementation | Searches archived transcripts, not local `state.db`. |
| `project_search` | Search projects | query/limit per implementation | Project metadata search. |

## HTTP bridge

The dashboard/plugin API exposes read-only routes and a POST whitelist:

```
POST /memory-center/api/tools/<name>
```

with the same non-secret tool names (`vault_search`, `memory_write`,
`memory_update`, `memory_propose`, `memory_get`, `history_search`, project tools,
and central aliases). Secret tools and arbitrary names return 404. The HTTP bridge
is primarily for the plugin/dashboard; MCP is the preferred client surface.

## Behaviour notes

- **Lexical vs semantic**: `memory_search` is lexical and cheap; `semantic_search`
  is explicit and uses the vector index. Semantic requires an embedding backend
  and a compatible index; without it, use lexical.
- **Limits**: all searches are bounded by `limit`/server-side caps. Do not treat
  results as full context; snippets are for recall.
- **Writes**: `memory_save` creates/versioning as implemented by the core;
  `memory_update` preserves history. `memory_delete` is a soft archive and is
  disabled until explicitly enabled.
- **Indexing**: `memory_index` drains queued/changed work within bounds. It is not
  a full reindex and does not replace a scheduled scan for direct vault edits.
- **Extraction**: bounded and opt-in; reads uploaded transcripts, not local
  `state.db`. Extraction results merge/dedupe against the ledger.
- **Sessions**: uploads are append-only by message ID. Conflicting IDs or
  acknowledgement mismatches fail rather than merge. The checkpoint advances only
  after the core acknowledges the last message.

## Model tools (OCR/embedding)

The bundled model gateway also exposes model tools on the same `/mcp` endpoint:

| Tool | Purpose | Parameters | Notes |
|---|---|---|---|
| `ocr` | OCR an image with Tesseract on Megamind | `image_base64`, optional `language` | Runs on Megamind at `:8085`; returns text. This is the only OCR path. |
| `embed` | Embed strings with Megamind's embedding model | `texts` | Runs on Megamind. |
| `transcribe` | Transcribe audio (Whisper) on Megamind | `audio_base64`, optional language | Runs on Megamind. |
| `synth` | Text-to-speech via Piper on Megamind | `text` | Returns base64 WAV. |
| `chat` | Chat completion on Megamind | `messages` | Model gateway. |

Policy: OCR always uses the `ocr` MCP tool. Do not run local Tesseract or load
local EmbeddingGemma LiteRT models / `.embedlibs` on the client. See
`docs/ocr-pipeline.md`.

## Client configuration

Generic MCP client (streamable HTTP):

```json
{
  "mcpServers": {
    "memory-core": {
      "url": "http://memory-core:8090/mcp",
      "headers": {
        "Authorization": "Bearer ${MEMORY_CENTER_TOKEN}"
      }
    }
  }
}
```

Hermes direct MCP: use `hermes mcp add` with the endpoint and bearer header (or
the plugin's remote mode, which uses the HTTP bridge). See `clients/README.md`.