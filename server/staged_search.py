"""Staging-only lexical-first dashboard adapter; production retriever is unchanged."""
import os
import re
import sqlite3
import time
from pathlib import Path
from memory_center import retriever


def search(cfg, q='', limit=10, include_archives=True, include_proposed=False, semantic=False):
    if not q.strip():
        return {'ok': False, 'error': 'query is required', 'result': None}
    started = time.monotonic()
    limit = max(1, min(int(limit), 50))
    # The full retriever parses every transcript on each call. Keep its native
    # lexical note/project ranking and consult the existing persistent FTS5
    # transcript index for archived material instead.
    result = retriever.retrieve(cfg, q, limit=limit, include_archives=False,
                                include_proposed=include_proposed, semantic=semantic)
    results = result['results']
    if re.fullmatch(r'prj_[a-z0-9]+', q, re.I) and not any(x['id'] == q for x in results):
        db = Path(cfg.projects_db)
        if db.is_file():
            with sqlite3.connect(db.as_uri() + '?mode=ro', uri=True) as con:
                row = con.execute('SELECT name, summary, status, updated_at FROM projects WHERE id=?', (q,)).fetchone()
            if row:
                name, summary, status, updated = row
                results.insert(0, {'source':'projects:'+q,'id':q,'path':'','title':name,'type':'project',
                    'status':status,'trust':'active','score':1.0,'method':'lexical+metadata',
                    'updated_at':str(updated),'content_hash':'','snippet':summary[:1200],
                    'body':summary,'components':{},'project':q,'native_entry':'',
                    'rag_stale':False,'index_mode':'sqlite','aliases':[],'sources':['projects:'+q]})
    if include_archives and len(results) < limit:
        index_path = Path(os.environ.get('MEMORY_CENTER_TRANSCRIPT_INDEX',
            str(Path(cfg.vault_root) / '_memory_center' / 'transcript_index.sqlite3')))
        if index_path.is_file():
            terms = re.findall(r'\w+', q, re.UNICODE)[:12]
            # FTS unicode61 splits underscores. Quoted phrases are escaped;
            # the path is checked against vault root before reading any hit.
            match = ' AND '.join('"'+t.replace('"','""')+'"' for t in terms)
            with sqlite3.connect(index_path.as_uri()+'?mode=ro', uri=True) as con:
                rows = con.execute('SELECT path FROM fts WHERE fts MATCH ? LIMIT ?',
                                   (match, min(200, limit*10))).fetchall() if match else []
            vault = Path(cfg.vault_root).resolve()
            for (rel,) in rows:
                path = (vault / rel).resolve()
                if not path.is_relative_to(vault) or not path.is_file():
                    continue
                text = path.read_text(encoding='utf-8', errors='replace')
                if not all(t.casefold() in text.casefold() for t in terms):
                    continue
                source = 'transcript:'+rel
                results.append({'source':source,'id':source,'path':str(path),'title':path.stem,
                    'type':'transcript','status':'active','trust':'archive','score':0.2,
                    'method':'lexical_fts5','updated_at':'','content_hash':'',
                    'snippet':text[:1200],'body':text[:4000],'components':{},'project':'',
                    'native_entry':'','rag_stale':False,'index_mode':'explicit_transcript',
                    'aliases':[],'sources':[source]})
                if len(results) >= limit:
                    break
            result['counts']['vault'] += sum(x['type']=='transcript' for x in results)
    result['results'] = results[:limit]
    result['limit'] = len(result['results'])
    result['duration_ms'] = int((time.monotonic()-started)*1000)
    return {'ok':True,'query':q,'result':result}
