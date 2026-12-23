#!/bin/bash
# Memory Center bounded extraction + index/lexical maintenance (Megamind).
# Reuses the existing timer/service: extraction first, then a bounded vault
# index scan (semantic); lexical is rebuilt only when the scan reports changes.
set -uo pipefail
cd /home/admin/memory-center-staging
export MEMORY_CENTER_VAULT=/home/admin/memory-stack/Obsidian
export MEMORY_CENTER_LEDGER=/home/admin/memory-stack/memory-center/ledger.sqlite3
export MEMORY_CENTER_RAG_DB=/home/admin/memory-stack/local-rag/memory.db
export MEMORY_CENTER_PROJECTS_DB=/home/admin/memory-stack/memory-center/projects.sqlite3
export MEMORY_CENTER_INDEX_MANIFEST=/home/admin/memory-stack/memory-center/localrag-vault-index.json
export MEMORY_CENTER_TOKEN_FILE=/home/admin/.config/memory-center/central.token
export MEMORY_CENTER_TOKEN="$(cat /home/admin/.config/memory-center/central.token)"
export MEMORY_CENTER_EXTRACTION=1
export MEMORY_CENTER_PROFILE=default
export MEMORY_CENTER_INDEX_URL=http://10.10.10.11:8082
export MEMORY_CENTER_SEMANTIC_DB=/home/admin/memory-stack/local-rag/memory-semantic.db
export MEMORY_CENTER_INDEX_DIMENSIONS=768
export MEMORY_CENTER_INDEX_TARGET=semantic
exec /home/admin/mcpvenv/bin/python - <<'PY'
import json
import sys

sys.path.insert(0, '/home/admin/memory-center-staging')
out = {'ok': False, 'extraction': None, 'index': None, 'lexical': None}

try:
    import central_backend as b
    from memory_center.central_extraction import extract_uploaded

    r = extract_uploaded(b.cfg, max_items=20)
    out['extraction'] = {k: r.get(k) for k in ('ok', 'processed', 'scanned', 'blocked', 'reason', 'timed_out')}
    out['extraction']['outcomes'] = len(r.get('outcomes') or [])
except Exception as exc:  # noqa: BLE001
    out['extraction'] = {'ok': False, 'error': f'{type(exc).__name__}: {exc}'}

try:
    from memory_center import tools

    idx = tools._get_indexer(b.cfg)
    inv = idx.inventory()
    counts = inv.get('counts') or {}
    out['index'] = {
        'ok': True,
        'inventory_counts': counts,
        'target_compatible': (inv.get('target_compatible') or {}).get('ok'),
        'fingerprint_ok': (inv.get('fingerprint') or {}).get('ok'),
    }
    if (inv.get('target_compatible') or {}).get('ok'):
        d = idx.drain(max_items=20, scan=True, reason='extract_timer_scan')
        out['index']['drain'] = {k: d.get(k) for k in ('ok', 'status', 'indexed', 'moved', 'deleted', 'deferred', 'failed', 'errors')}
        out['index']['ok'] = bool(d.get('ok'))
    else:
        out['index']['ok'] = False
except Exception as exc:  # noqa: BLE001
    out['index'] = {'ok': False, 'error': f'{type(exc).__name__}: {exc}'}
    counts = {}
    drain = {}

index_ok = bool((out['index'] or {}).get('ok'))
counts = (out['index'] or {}).get('inventory_counts') or {}
drain = (out['index'] or {}).get('drain') or {}
state_path = '/home/admin/memory-stack/memory-center/.extract_state.json'

changed = False
for k in ('indexed', 'moved', 'deleted', 'failed', 'errors'):
    v = drain.get(k)
    if isinstance(v, (int, float)) and v > 0:
        changed = True
if counts.get('changed'):
    changed = True
# A bare `new` count can be a queue/manifest artifact; only treat it as a
# content change when the inventory reports an unmatched, missing or orphaned
# entry, or when the number of vault files has grown since the last run.
if counts.get('new') and any(counts.get(k) for k in ('missing_from_vault', 'manifest_only', 'keep_missing', 'unknown_target_counts')):
    changed = True

last_vault = None
last_indexed = None
try:
    st = json.load(open(state_path))
    last_vault = st.get('vault_files')
    last_indexed = st.get('indexed_entries')
except Exception:
    pass

vault_files = counts.get('vault_files')
indexed_entries = counts.get('indexed_entries')
if isinstance(vault_files, (int, float)) and isinstance(last_vault, (int, float)) and vault_files > last_vault:
    changed = True
if isinstance(indexed_entries, (int, float)) and isinstance(last_indexed, (int, float)) and indexed_entries < last_indexed:
    changed = True

# Skip the full lexical rebuild only when the indexer reports no new, modified,
# moved, deleted or failed work and the inventory has no pending vault changes.
if index_ok and not changed:
    out['lexical'] = {
        'ok': True,
        'skipped': True,
        'reason': 'no_changes',
        'inventory_counts': counts,
        'drain': drain,
    }
else:
    try:
        from lexical_sync import rebuild

        out['lexical'] = rebuild(
            '/home/admin/memory-stack/local-rag/memory.db',
            '/home/admin/memory-stack/local-rag/memory-semantic.db',
        )
        out['lexical']['changed'] = bool(changed)
    except Exception as exc:  # noqa: BLE001
        out['lexical'] = {'ok': False, 'error': f'{type(exc).__name__}: {exc}', 'changed': bool(changed)}

# Remember the scanned counts so the next timer run can distinguish a real
# vault change from a persistent queue/manifest artifact.
try:
    json.dump({'vault_files': counts.get('vault_files'), 'indexed_entries': counts.get('indexed_entries'), 'changed': bool(changed)}, open(state_path, 'w'), sort_keys=True)
except Exception:
    pass

out['ok'] = bool(
    (out['extraction'] or {}).get('ok', False)
    and index_ok
    and (out['lexical'] or {}).get('ok', False)
)
print(json.dumps(out, sort_keys=True, default=str))
sys.exit(0 if out['ok'] else 1)
PY
