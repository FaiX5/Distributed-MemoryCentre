"""Staged central ingestion using the native archive renderer and ledger.

Agents upload bounded, numbered message batches; no Hermes state.db is read.
"""
import hashlib
import re
from pathlib import Path

from memory_center import archival, transcript_index
from memory_center.ledger import Ledger
from memory_center.redaction import scrub


def upload_messages(cfg, agent_id, session_id, messages, session=None, after_message_id=None, title='Hermes session'):
    """Persist a client batch, acknowledging only the durable message watermark.

    Hermes message IDs are global: numeric gaps between this session's messages
    are valid. A gap is a missing acknowledgement prefix or non-monotone batch.
    """
    import json
    from memory_center.redaction import scrub_detail
    # A non-default Hermes profile is namespaced as base:profile. Validate
    # each component, not arbitrary punctuation or path separators.
    component = r'[A-Za-z0-9_-]+'
    valid_agent = (isinstance(agent_id, str) and len(agent_id) <= 128 and
                   re.fullmatch(rf'{component}(?::{component})?', agent_id))
    valid_session = (isinstance(session_id, str) and
                     re.fullmatch(r'[A-Za-z0-9_-]{1,128}', session_id))
    if not valid_agent or not valid_session:
        return {'ok': False, 'error': 'invalid agent/session id'}
    if not isinstance(session, (dict, type(None))) or (session is not None and not isinstance(session.get('title', ''), str)):
        return {'ok': False, 'error': 'invalid session metadata'}
    title = (session or {}).get('title') or title
    if not isinstance(title, str) or len(title) > 500:
        return {'ok': False, 'error': 'invalid title'}
    if not isinstance(messages, list) or not 1 <= len(messages) <= 200:
        return {'ok': False, 'error': 'messages must be a batch of 1..200'}
    if after_message_id is not None and (type(after_message_id) is not int or after_message_id < 0):
        return {'ok': False, 'error': 'invalid after_message_id'}
    records = []
    originals = []
    for message in messages:
        mid = message.get('message_id', message.get('id')) if isinstance(message, dict) else None
        if not isinstance(message, dict) or type(mid) is not int or mid < 1 or message.get('role') not in ('user', 'assistant', 'tool') or not isinstance(message.get('content'), str) or len(message['content'].encode('utf-8')) > 200000:
            return {'ok': False, 'error': 'invalid message'}
        try:
            ts = float(message.get('ts', message.get('timestamp', 0)))
        except (TypeError, ValueError):
            return {'ok': False, 'error': 'invalid timestamp'}
        if not __import__('math').isfinite(ts):
            return {'ok': False, 'error': 'invalid timestamp'}
        original = scrub_detail(message)
        # Tool contents are never retained, even in the metadata sidecar.
        if message['role'] == 'tool':
            original['content'] = ''
        originals.append(original)
        content = scrub(original['content'])
        calls = original.get('tool_calls') or []
        if not isinstance(calls, list):
            return {'ok': False, 'error': 'invalid tool_calls'}
        records.append({'message_id': mid, 'uid': str(original.get('uid') or f'm{mid}'),
            'role': message['role'], 'content': content, 'ts': ts,
            'content_hash': hashlib.sha256(content.encode()).hexdigest(),
            'is_summary': bool(original.get('is_summary', False)),
            'compacted': bool(original.get('compacted', False)),
            'active': bool(original.get('active', True)), 'tool_calls': calls,
            'tool_name': str(original.get('tool_name') or ''),
            'tool_call_id': str(original.get('tool_call_id') or ''),
            'absorbed_uids': original.get('absorbed_uids') or [],
            'finish_reason': str(original.get('finish_reason') or '')})
    ids = [r['message_id'] for r in records]
    if ids != sorted(set(ids)):
        return {'ok': False, 'error': 'message ids must be strictly increasing'}
    key = agent_id + '__' + session_id
    root = Path(cfg.vault_root) / 'Sessions' / 'Hermes' / agent_id
    path = root / (session_id + '.md')
    summary_path = root / (session_id + '.summaries.md')
    card_path = root / '_index' / (session_id + '.md')
    metadata_path = Path(cfg.vault_root) / '_memory_center' / 'uploads' / agent_id / (session_id + '.json')
    with Ledger(cfg.ledger_path) as ledger:
        conn = ledger.connect()
        existing = {int(row['message_id']): row for row in conn.execute(
            'SELECT message_id, content_hash FROM hermes_archive_fts WHERE session_id=?', (key,))}
        last = max(existing, default=0)
        after = last if after_message_id is None else after_message_id
        if after > last or (after < last and any(i not in existing for i in ids if i <= last)):
            return {'ok': False, 'error': 'upload gap: acknowledgement prefix unavailable', 'last_message_id': last}
        for r in records:
            previous = existing.get(r['message_id'])
            if previous and previous['content_hash'] != r['content_hash']:
                return {'ok': False, 'error': 'message id conflict', 'last_message_id': last}
        previous_metadata = json.loads(metadata_path.read_text(encoding='utf-8')) if metadata_path.exists() else {'messages': []}
        by_id = {m.get('message_id', m.get('id')): m for m in previous_metadata['messages']}
        for original, mid in zip(originals, ids):
            if mid in by_id and by_id[mid] != original:
                return {'ok': False, 'error': 'message metadata conflict', 'last_message_id': last}
        fresh = [r for r in records if r['message_id'] not in existing]
        if not fresh:
            return {'ok': True, 'session_id': key, 'source': f'{agent_id}:{session_id}',
                    'new_messages': 0, 'extraction_queued': 0, 'message_count': len(existing),
                    'last_message_id': last, 'path': str(path), 'summary_path': str(summary_path),
                    'index_path': str(card_path), 'metadata_path': str(metadata_path),
                    'reason': 'duplicate_batch'}
        if fresh[0]['message_id'] <= last:
            return {'ok': False, 'error': 'out-of-order backfill requires source replay', 'last_message_id': last}
        if ids[0] <= after:
            return {'ok': False, 'error': 'upload gap or stale batch', 'last_message_id': last}
        if not path.exists() and existing:
            return {'ok': False, 'error': 'archive missing; source replay required', 'last_message_id': last}
        session_row = {'id': key, 'title': title, 'started_at': min(r['ts'] for r in records),
            'last_activity_at': max(r['ts'] for r in records)}
        if not path.exists():
            text = archival._render_transcript(session_row, fresh, include_tool_output=False)
            summary = archival._render_summaries(session_row, fresh)
        else:
            text = path.read_text(encoding='utf-8')
            summary = summary_path.read_text(encoding='utf-8') if summary_path.exists() else archival._render_summaries(session_row, [])
            visible = [r for r in fresh if not r['is_summary']]
            summaries = [r for r in fresh if r['is_summary']]
            if visible:
                text = archival._append_section(text, [archival._render_message(r, include_tool_output=False) for r in visible], 'Appended messages')
            if summaries:
                summary = archival._append_section(summary, [archival._render_message(r, include_tool_output=False) for r in summaries], 'Appended summaries')
            text = archival._refresh_frontmatter_ids(text, sorted(set(archival._frontmatter_ids(text, 'message_ids')) | {r['message_id'] for r in visible}), sorted(set(archival._frontmatter_ids(text, 'summary_ids')) | {r['message_id'] for r in summaries}))
            summary = archival._refresh_frontmatter_ids(summary, [], sorted(set(archival._frontmatter_ids(summary, 'summary_ids')) | {r['message_id'] for r in summaries}))
        if fresh:
            archival._write_atomic(path, text)
            archival._write_atomic(summary_path, summary)
        card = (card_path.read_text(encoding='utf-8') if card_path.exists() and not any(r['is_summary'] for r in fresh) else archival._build_index_card(session_row, fresh))
        if fresh:
            archival._write_atomic(card_path, card)
            ledger.archive_fts_upsert_messages(key, [{**r, 'path': str(path)} for r in fresh])
        count = len(archival._frontmatter_ids(text, 'message_ids'))
        durable_last = max(last, ids[-1])
        ledger.archive_index_upsert(key, path=str(path), content_hash=hashlib.sha256(text.encode()).hexdigest(),
            message_count=count, last_message_id=durable_last,
            summary_path=str(summary_path), summary_hash=hashlib.sha256(summary.encode()).hexdigest(),
            index_path=str(card_path), index_hash=hashlib.sha256(card.encode()).hexdigest(), profile=agent_id)
        if fresh:
            try:
                indexed = transcript_index.upsert_files(cfg, [path, summary_path, card_path])
            except Exception as exc:
                ledger.set_index_status(key, status='not_indexed', attempts=1, indexed_at=None, error=str(exc))
                indexed = 0
        else:
            indexed = 0
        by_id.update({mid: original for mid, original in zip(ids, originals)})
        archival._write_atomic(metadata_path, json.dumps({'source': f'{agent_id}:{session_id}',
            'session': scrub_detail(session or {'title': title}), 'messages': [by_id[i] for i in sorted(by_id)]}, ensure_ascii=False))
        # A crash here is recoverable by mc-extract's archive-row scan.
        from memory_center.central_extraction import queue_uploaded
        queued = queue_uploaded(cfg, agent_id, session_id, fresh)
        # The ledger and sidecar are both durable before this acknowledgement.
        return {'ok': True, 'session_id': key, 'source': f'{agent_id}:{session_id}',
            'new_messages': len(fresh), 'extraction_queued': queued, 'message_count': count, 'last_message_id': durable_last,
            'path': str(path), 'summary_path': str(summary_path), 'index_path': str(card_path),
            'metadata_path': str(metadata_path), 'lexical_files_indexed': indexed}


def search_notes(cfg, query, limit=5):
    """Vault-authoritative lexical retrieval; no embedder or local-RAG schema."""
    from memory_center import retriever
    query = (query or '').strip()
    if not query:
        return {'ok': False, 'error': 'query is required', 'results': []}
    limit = max(1, min(int(limit), 20))
    hits = []
    for path in (Path(cfg.vault_root) / 'memory').rglob('*.md'):
        if any(part in ('quarantine', 'archive', '_backup_stubs', '_memory_center') for part in path.parts):
            continue
        try:
            text = path.read_text(encoding='utf-8')
        except (OSError, UnicodeError):
            continue
        terms = retriever.tokenize(query)
        score = sum(text.casefold().count(t.casefold()) for t in terms)
        if score and all(t.casefold() in text.casefold() for t in terms):
            hits.append({'path': path.relative_to(cfg.vault_root).as_posix(), 'source': 'vault',
                'score': score, 'snippet': scrub(text[:500]), 'trust': 'memory'})
    hits.sort(key=lambda hit: (-hit['score'], hit['path']))
    return {'ok': True, 'query': scrub(query), 'mode': 'lexical', 'total': min(len(hits), limit),
        'results': hits[:limit], 'degraded': False}
