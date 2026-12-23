#!/usr/bin/env python3
"""Incrementally upload changed local Hermes sessions to a Memory Core.

Reads the local state.db read-only. The checkpoint advances only after the core
acknowledges the exact last message ID. Exits nonzero only if nothing could be
uploaded; individual rejected sessions are logged and skipped.
"""
import importlib.util
import json
import os
import sqlite3
import sys
from pathlib import Path

REMOTE_URL = os.environ.get("MEMORY_CENTER_REMOTE_URL", "http://memory-core:8090/memory-center")
TOKEN_FILE = os.environ.get("MEMORY_CENTER_REMOTE_TOKEN_FILE", "/etc/memory-center/token")
AGENT_ID = os.environ.get("AGENT_ID", "optimusprime")
PROFILE = os.environ.get("PROFILE", "raspicoder")
HERMES_HOME = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
CUTOVER_FLOOR = int(os.environ.get("CUTOVER_FLOOR", "0"))
BATCH_SIZE = int(os.environ.get("UPLOAD_BATCH_SIZE", "200"))

HOME = HERMES_HOME / "profiles" / PROFILE
PLUGIN = HOME / "plugins" / "memory_center"
if not PLUGIN.exists():
    PLUGIN = HERMES_HOME / "plugins" / "memory_center"

os.environ["MEMORY_CENTER_REMOTE_URL"] = REMOTE_URL
os.environ["MEMORY_CENTER_REMOTE_TOKEN_FILE"] = TOKEN_FILE

spec = importlib.util.spec_from_file_location(
    "dml_sync_profile", PLUGIN / "__init__.py", submodule_search_locations=[str(PLUGIN)]
)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)

from dml_sync_profile.memory_center import session_upload  # noqa: E402

os.environ["HERMES_HOME"] = str(HERMES_HOME)
cfg = module.load_config({"enabled": True})
state_db = HOME / "state.db"
checkpoint = session_upload.checkpoint_path(HOME)
identity = session_upload.agent_identity(AGENT_ID, PROFILE)

conn = sqlite3.connect(f"file:{state_db}?mode=ro", uri=True)
try:
    if CUTOVER_FLOOR > 0:
        sessions = [row[0] for row in conn.execute(
            "select session_id from messages where timestamp >= ? "
            "group by session_id order by min(id)", (CUTOVER_FLOOR,))]
    else:
        sessions = [row[0] for row in conn.execute(
            "select distinct session_id from messages order by min(id)")]
finally:
    conn.close()

summary = {"agent": AGENT_ID, "profile": PROFILE, "sessions": 0,
           "uploaded_messages": 0, "failed": []}
print(f"agent={AGENT_ID} profile={PROFILE} candidate_sessions={len(sessions)}", flush=True)

for sid in sessions:
    total = 0
    for _ in range(100):
        result = session_upload.upload(state_db, checkpoint, identity, sid, cfg=cfg, batch_size=BATCH_SIZE)
        if not result.get("ok"):
            print("FAILED", sid[:32], result.get("error"), flush=True)
            summary["failed"].append({"session_id": sid, "error": result.get("error")})
            break
        count = int(result.get("uploaded") or 0)
        total += count
        if not count:
            break
    else:
        summary["failed"].append({"session_id": sid, "error": "batch limit"})
        continue
    if total:
        print("session", sid[:32], "uploaded", total, flush=True)
    summary["sessions"] += 1
    summary["uploaded_messages"] += total

print("SUMMARY", json.dumps(summary, separators=(",", ":")), flush=True)
sys.exit(1 if summary["failed"] and summary["uploaded_messages"] == 0 else 0)