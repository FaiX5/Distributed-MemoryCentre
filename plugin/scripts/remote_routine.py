#!/usr/bin/env python3
"""Opt-in Pi cron adapter. Never invokes a local Memory Center worker."""
import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from memory_center import remote_client, session_upload  # noqa: E402
from memory_center.config import load_config  # noqa: E402

LIMITS = {'health': (1, 30), 'index': (20, 780), 'extract': (50, 600), 'archive': (50, 600)}
PROFILES = ('default', 'raspicoder')


def profile_home(name):
    base = Path(os.environ.get('MEMORY_CENTER_CLIENT_HOME', str(Path.home() / '.hermes')))
    return base if name == 'default' else base / 'profiles' / name


def flush(profile, limit=10):
    """Retry recent and unfinished session tails, not only the active turn."""
    home = profile_home(profile)
    state = home / 'state.db'
    if not state.is_file():
        return {'uploaded': 0, 'deferred': 'state.db missing'}
    checkpoint = session_upload.checkpoint_path(home)
    agent = session_upload.agent_identity(os.environ.get('MEMORY_CENTER_AGENT_ID', '').strip(), profile)
    cfg = load_config(profile=profile)
    cfg.profile_root = str(home)
    try:
        positions = json.loads(checkpoint.read_text()) if checkpoint.exists() else {}
        with sqlite3.connect(f'file:{state}?mode=ro', uri=True) as db:
            rows = db.execute('SELECT session_id, MAX(id) FROM messages GROUP BY session_id ORDER BY MAX(id) DESC LIMIT 200').fetchall()
        pending = [(sid, last) for sid, last in rows if last > int(positions.get(f'{agent}:{sid}', 0))]
        uploaded = 0
        for sid, _ in pending[:limit]:
            result = session_upload.upload(state, checkpoint, agent, sid, cfg=cfg)
            if not result.get('ok'):
                return {'uploaded': uploaded, 'deferred': result.get('error', 'upload rejected')}
            uploaded += result.get('uploaded', 0)
        remaining = json.loads(checkpoint.read_text()) if checkpoint.exists() else {}
        return {'uploaded': uploaded, 'pending_sessions': max(0, len(pending) - limit),
                'pending_batches': sum(last > int(remaining.get(f'{agent}:{sid}', 0))
                                       for sid, last in pending[:limit]),
                'scan_saturated': len(rows) == 200}
    except (OSError, ValueError, sqlite3.Error, KeyError) as exc:
        return {'uploaded': 0, 'deferred': type(exc).__name__}


def run(kind):
    if kind not in LIMITS:
        raise ValueError('unknown routine')
    if not remote_client.enabled():
        return {'ok': False, 'status': 'deferred', 'reason': 'remote URL not configured'}
    if kind == 'archive' and os.environ.get('MEMORY_CENTER_SESSION_UPLOAD') == '1':
        if not os.environ.get('MEMORY_CENTER_AGENT_ID'):
            return {'ok': False, 'status': 'deferred', 'reason': 'agent identity missing'}
        uploads = {p: flush(p) for p in PROFILES}
    else:
        uploads = {}
    count, seconds = LIMITS[kind]
    results = {}
    # One shared index pass; other jobs have profile-scoped work.
    for profile in (('default',) if kind == 'index' else PROFILES):
        try:
            result = remote_client._request('POST', 'tools/routine_run', {
                'routine': kind, 'profile': profile, 'max_jobs': count,
                'max_seconds': seconds, 'origin': 'optimusprime-cron',
            })
            if not isinstance(result, dict) or result.get('ok') is not True or result.get('status') != 'ok':
                results[profile] = {'status': 'deferred', 'reason': 'remote routine rejected'}
            else:
                results[profile] = {'status': 'ok'}
        except (HTTPError, URLError, OSError, ValueError) as exc:
            results[profile] = {'status': 'deferred', 'reason': type(exc).__name__}
    deferred = (any(r['status'] != 'ok' for r in results.values()) or
                any(u.get('deferred') or u.get('pending_sessions') or u.get('pending_batches') or u.get('scan_saturated')
                    for u in uploads.values()))
    return {'ok': not deferred, 'status': 'deferred' if deferred else 'ok', 'routine': kind,
            'remote': results, 'uploads': uploads}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('routine', choices=LIMITS)
    args = parser.parse_args()
    print(json.dumps(run(args.routine), sort_keys=True))
