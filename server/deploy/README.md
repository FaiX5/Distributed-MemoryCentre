# Deployment references

These files are the service definitions used by the reference deployment. Adapt
paths/users/ports to your host; the core itself is configured entirely by
environment variables.

## `memory-center-extract-once.sh`

Bounded extraction + index/lexical maintenance, intended for a timer (e.g. every
5 minutes). It:

1. Runs bounded extraction from uploaded sessions.
2. Runs a bounded index drain/scan (hash-based; embeds only changes).
3. Rebuilds lexical search only when the inventory reports real changes.

The checked-in copy is the reference script from the deployed host. It contains
that host's absolute paths (`/home/admin/...`, `/home/admin/mcpvenv`). For
another deployment, either edit the exports/paths or replace them with your
environment variables; `server/README.md` lists the required
`MEMORY_CENTER_*` variables. Keep the token in a `0600` file and point
`MEMORY_CENTER_TOKEN_FILE` at it.

## `memory-core.service`

Systemd example for the consolidated gateway. Adjust:

- `User`/`Group` and paths (`/opt/distributed-memory-layer`, `.venv`).
- `EnvironmentFile=/etc/distributed-memory-layer/env` (mode `0600`).
- Bind address: `127.0.0.1` behind a TLS reverse proxy is recommended; use a
  private address if clients are on a private network.

Enable:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now memory-core.service
```

## Timer example

The maintenance script is meant to be periodic. A system timer example:

```ini
[Unit]
Description=Memory Core maintenance (extract/index/lexical)

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min

[Install]
WantedBy=timers.target
```

with a service that runs `memory-center-extract-once.sh`. Keep the work bounded;
the script already limits batch sizes and relies on the core's resource gates.

## Live deployment note

The reference core runs as a user service with a drop-in setting `PYTHONPATH` and
all `MEMORY_CENTER_*` paths. The repository stores the same code and deploy
references; it does not perform automatic git-based deployment on the host. If
you want pull-and-restart automation, add it deliberately with health checks and
a rollback path.