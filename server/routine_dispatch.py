"""Bounded routines for the single Megamind Memory Center backend.

The Pi only uploads state.db session tails. Megamind owns extraction and
indexing; legacy archive jobs are never run against absent Pi state.db files.
"""
import re
import time
from pathlib import Path


def routine_run(routine: str, profile: str = 'default', max_jobs: int = 20,
                max_seconds: int = 600, origin: str = 'remote') -> dict:
    if routine not in ('health', 'index', 'extract', 'archive'):
        raise ValueError('unknown routine')
    if not isinstance(profile, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', profile):
        raise ValueError('invalid profile')
    if type(max_jobs) is not int or not 1 <= max_jobs <= 50:
        raise ValueError('invalid max_jobs')
    if type(max_seconds) is not int or not 1 <= max_seconds <= 3600:
        raise ValueError('invalid max_seconds')
    if not isinstance(origin, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', origin):
        raise ValueError('invalid origin')

    from central_backend import cfg
    from memory_center.ledger import Ledger

    if routine == 'extract':
        from memory_center.central_extraction import extract_uploaded
        result = extract_uploaded(cfg, max_items=min(max_jobs, 20),
                                  deadline=time.monotonic() + min(max_seconds, 8))
        return {'routine': routine, 'profile': profile, 'accepted': True, **result}

    if routine == 'index':
        from memory_center import tools
        indexer = tools._get_indexer(cfg)
        fingerprint = indexer.fingerprint_state()
        if not fingerprint.get('ok'):
            return {'ok': False, 'routine': routine, 'status': 'blocked',
                    'profile': profile, 'accepted': False,
                    'reason': 'cache_fingerprint_mismatch', 'fingerprint': fingerprint}
        result = indexer.drain(max_items=min(max_jobs, 20),
                               reason='central_pending_only', scan=False)
        return {'routine': routine, 'profile': profile,
                'accepted': bool(result.get('ok')), **result}

    with Ledger(cfg.ledger_path) as ledger:
        conn = ledger.connect()
        if routine == 'health':
            pending = conn.execute("SELECT count(*) FROM extraction_jobs WHERE status='pending'").fetchone()[0]
            return {'ok': Path(cfg.vault_root).is_dir() and Path(cfg.ledger_path).is_file(),
                    'routine': routine, 'status': 'ok', 'profile': profile,
                    'pending_extraction': pending, 'accepted': True}
        if routine == 'archive':
            pending = conn.execute("SELECT count(*) FROM archive_jobs WHERE status='pending'").fetchone()[0]
            uploads = conn.execute("SELECT count(*) FROM archive_index WHERE session_id LIKE 'optimusprime%'").fetchone()[0]
            return {'ok': pending == 0, 'routine': routine, 'status': 'upload_based',
                    'profile': profile, 'uploaded_sessions': uploads,
                    'pending_legacy_jobs': pending, 'accepted': True}
