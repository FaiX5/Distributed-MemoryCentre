"""Bounded, opt-in drain of uploaded user turns through the existing extractor."""
import hashlib
import json
import time
from pathlib import Path

from . import extraction, performance
from .ledger import Ledger


def queue_uploaded(cfg, agent_id, session_id, records):
    """Queue uploaded user IDs without persisting message bodies in the queue."""
    key = f'{agent_id}__{session_id}'
    count = 0
    with Ledger(cfg.ledger_path) as ledger:
        for row in records:
            if row['role'] != 'user':
                continue
            mid = int(row['message_id'])
            digest = row['content_hash']
            result = ledger.enqueue_extraction(message_id=mid, session_id=key,
                content_hash=digest, dedupe_key=f'upload:{key}:{mid}',
                user_message='', message_ts=row['ts'], source='uploaded', profile=cfg.profile)
            if result['deduplicated']:
                if result['job']['content_hash'] != digest:
                    raise ValueError('uploaded extraction job hash conflict')
            else:
                count += 1
    return count


def extract_uploaded(cfg, max_items=20, profile=None, deadline=None):
    """Scan new archive rows and process at most max_items; no worker is started."""
    if type(max_items) is not int or not 1 <= max_items <= 50:
        return {'ok': False, 'error': 'max_items must be 1..50', 'processed': 0}
    if not cfg.automatic_extraction.get('enabled'):
        return {'ok': False, 'blocked': True, 'reason': 'automatic extraction disabled', 'processed': 0}
    gate = performance.guard(cfg.performance)
    if not gate['ok'] or extraction._resource_deferred(cfg):
        return {'ok': False, 'blocked': True, 'reason': gate['reasons'] or ['resource pressure'], 'processed': 0}
    with Ledger(cfg.ledger_path) as ledger:
        ledger.reclaim_stale_extraction_jobs(lease_seconds=cfg.automatic_extraction.get('job_lease_seconds', 120),
            max_attempts=cfg.automatic_extraction.get('max_attempts', 5))
        conn = ledger.connect()
        cursor = int(ledger.get_meta('uploaded_extraction_rowid', 0))
        rows = conn.execute('SELECT rowid, session_id, message_id, role, ts, content_hash FROM hermes_archive_fts WHERE rowid>? ORDER BY rowid LIMIT ?', (cursor, max_items)).fetchall()
        for row in rows:
            if deadline is not None and time.monotonic() >= deadline:
                return {'ok': False, 'timed_out': True, 'processed': 0}
            if row['role'] == 'user':
                agent, sep, session = row['session_id'].partition('__')
                if not sep:
                    # Legacy/non-uploaded row: not an agent__session key.
                    continue
                queue_uploaded(cfg, agent, session, [row])
            ledger.set_meta('uploaded_extraction_rowid', row['rowid'])
    outcomes = []
    for _ in range(max_items):
        if deadline is not None and time.monotonic() >= deadline:
            return {'ok': False, 'timed_out': True, 'processed': sum(o['status'] == 'done' for o in outcomes), 'outcomes': outcomes}
        if extraction._resource_deferred(cfg):
            return {'ok': False, 'blocked': True, 'processed': sum(o['status'] == 'done' for o in outcomes), 'outcomes': outcomes}
        outcome = extraction.process_one(cfg, worker_name='mc-extract')
        if outcome['status'] == 'idle':
            break
        outcomes.append(outcome)
        if outcome['status'] != 'done':
            break
    return {'ok': all(o.get('ok') for o in outcomes), 'processed': sum(o['status'] == 'done' for o in outcomes),
            'outcomes': outcomes, 'scanned': len(rows)}
