# Clients

## MCP client

Any MCP client that supports streamable HTTP and bearer headers can connect to:

```
URL:   http://memory-core:8090/mcp
Auth:  Authorization: Bearer <token>
```

`mcp-client.example.json` shows a generic client config. For Hermes, prefer the
plugin in remote mode (HTTP bridge) or add the MCP server directly; both reach
the same core.

## Session uploader

`sync_recent_sessions.py` incrementally uploads changed local sessions to the
core. It is intended to run per device/profile on a timer.

Required environment (or edit the defaults):

```
MEMORY_CENTER_REMOTE_URL=http://memory-core:8090/memory-center
MEMORY_CENTER_REMOTE_TOKEN_FILE=/etc/memory-center/token
AGENT_ID=optimusprime                 # stable identity for this device
PROFILE=raspicoder                    # Hermes profile with state.db
HERMES_HOME=~/.hermes
```

Optional:

```
CUTOVER_FLOOR=1797800000              # conservative overlap timestamp
UPLOAD_BATCH_SIZE=200
```

Run:

```bash
python3 clients/sync_recent_sessions.py
```

Behaviour:

- Reads the local `state.db` read-only.
- Uploads messages after the checkpointed ID in batches.
- Advances the checkpoint only after the core acknowledges the exact last ID.
- Exits nonzero only if nothing could be uploaded; individual rejected sessions
  are logged and skipped so one bad session does not block the device.
- Keeps tool output out of the payload and applies the core's redaction.

Do not run two uploaders for the same agent/profile concurrently; the checkpoint
lock protects within a host, but coordinate scheduled runs.