"""Staged Memory Center: existing dashboard logic + authenticated HTTP/MCP.

This module requires explicit central data paths; it does not migrate state.db.
"""
import hmac
import inspect
import json
import os
import re
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from starlette.routing import Route
from memory_center import tools, projects
from central_ingest import upload_messages, search_notes
from staged_search import search as _staged_dashboard_search
from routine_dispatch import routine_run
from memory_center.config import load_config


def configure():
    keys = ('MEMORY_CENTER_VAULT', 'MEMORY_CENTER_LEDGER', 'MEMORY_CENTER_RAG_DB',
            'MEMORY_CENTER_PROJECTS_DB', 'MEMORY_CENTER_INDEX_MANIFEST')
    if any(not os.environ.get(k) for k in keys):
        raise RuntimeError('Explicit central vault, ledger, RAG, projects and index manifest paths required')
    cfg = load_config({'enabled': True, 'state_db': ''}, profile='default')
    cfg.state_db = str(Path(cfg.vault_root) / '_memory_center' / 'nonexistent-state.db')
    cfg.native_memory_dir = str(Path(cfg.vault_root) / '_memory_center' / 'nonexistent-native')
    cfg.native_sync['enabled'] = False
    cfg.automatic_extraction['enabled'] = False
    cfg.session_archive['enabled'] = False
    cfg.indexer['dimensions'] = 768
    # Preserve the migrated manifest's original retrieval fingerprint.  Do not
    # change its model/chunking rules or trigger a full index scan: only queued
    # new/modified notes may be embedded against the existing Nomic store.
    cfg.indexer['exclude_globs'] = [
        '**/Sessions/**', '**/transcripts/**', '**/Archive/**',
        '**/Archive/*.md', '**/_stubs/**', '**/stubs/**',
    ]
    # Never load a model by default. Opt-in indexing uses the plugin's real
    # resource-gated Indexer with operator-supplied backend, URL and dimension.
    cfg.indexer["worker_enabled"] = os.environ.get("MEMORY_CENTER_INDEX_WORKER", "1") == "1"
    cfg.indexer["scan_interval_seconds"] = int(os.environ.get("MEMORY_CENTER_SCAN_INTERVAL", "60"))
    cfg.write['index_after_write'] = False
    if os.environ.get('MEMORY_CENTER_INDEX_URL'):
        if not os.environ.get('MEMORY_CENTER_SEMANTIC_DB'):
            raise RuntimeError('MEMORY_CENTER_SEMANTIC_DB required with HTTP indexing')
        cfg.indexer.update(embedding_backend='http',
                           embedder_url=os.environ['MEMORY_CENTER_INDEX_URL'],
                           semantic_db_path=os.environ['MEMORY_CENTER_SEMANTIC_DB'],
                           dimensions=int(os.environ.get('MEMORY_CENTER_INDEX_DIMENSIONS', '768')),
                           target=os.environ.get('MEMORY_CENTER_INDEX_TARGET', 'semantic'))
        cfg.write['index_after_write'] = os.environ.get('MEMORY_CENTER_INDEX_ON_WRITE') == '1'
    if os.environ.get('MEMORY_CENTER_EXTRACTION') == '1':
        cfg.automatic_extraction['enabled'] = True
        cfg.performance['auto_memory_ops'] = 'allow'
    return cfg


cfg = configure()
# Reuse the actual plugin dashboard implementation, not a reimplementation.
# A narrow import adapter supplies only the FastAPI decorator/Query surface;
# Starlette performs HTTP routing/validation because FastAPI is not installed.
from dashboard import plugin_api as dashboard_api  # noqa: E402

dashboard_api._cfg = lambda: cfg
dashboard_api._state_path = lambda: Path(cfg.state_db)
dashboard_api.ROOT = Path(cfg.vault_root)
# Keep the dashboard response envelope and fields; only the staging search
# provider changes. The original plugin code is not modified.
def dashboard_search(q='', limit=10, include_archives=True, include_proposed=False, semantic=False):
    return _staged_dashboard_search(cfg, q=q, limit=limit,
        include_archives=include_archives, include_proposed=include_proposed,
        semantic=semantic)

dashboard_api.search = dashboard_search


def central_history(limit: int = 50) -> dict:
    """Central archive listing, never a local Hermes state.db query."""
    import sqlite3
    if not Path(cfg.ledger_path).is_file():
        return {'ok': True, 'sessions': []}
    con = sqlite3.connect(f'file:{cfg.ledger_path}?mode=ro', uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute('SELECT session_id, profile, path, message_count, updated_at, index_status FROM archive_index ORDER BY updated_at DESC LIMIT ?', (max(1, min(int(limit), 500)),)).fetchall()
        return {'ok': True, 'sessions': [{'id': r['session_id'], 'source': r['profile'],
            'title': Path(r['path']).stem, 'started_at': None, 'last_activity_at': r['updated_at'],
            'message_count': r['message_count'], 'archived': True, 'index_status': r['index_status']}
            for r in rows]}
    except sqlite3.Error as exc:
        return {'ok': False, 'error': str(exc), 'sessions': []}
    finally:
        con.close()
tools._cfg = lambda value=None: value or cfg

mcp = FastMCP('central-memory-center', transport_security=TransportSecuritySettings(
    enable_dns_rebinding_protection=True,
    allowed_hosts=['10.10.10.11', '10.10.10.11:*', 'localhost', 'localhost:*', '127.0.0.1', '127.0.0.1:*'],
    allowed_origins=['http://10.10.10.11:*', 'http://localhost:*', 'http://127.0.0.1:*'],
))


@mcp.tool()
def memory_search(query: str, limit: int = 5) -> dict:
    return search_notes(cfg, query=query, limit=limit)


@mcp.tool()
def semantic_search(query: str, limit: int = 5) -> dict:
    """Explicit opt-in dense search; lexical never invokes the embedder."""
    db = cfg.indexer.get('semantic_db_path')
    url = cfg.indexer.get('embedder_url')
    if not url or not db or not Path(db).is_file():
        return {'ok': False, 'error': 'semantic index not configured', 'results': []}
    from memory_center.semantic_index import SemanticIndex
    index = SemanticIndex(db_path=db, dimensions=768, base_url=url)
    try:
        return {'ok': True, 'mode': 'semantic', 'results': index.search(query, limit=max(1, min(limit, 20)), namespace=cfg.namespace)}
    except Exception as exc:
        return {'ok': False, 'error': type(exc).__name__, 'results': []}
    finally:
        index.close()


@mcp.tool()
def memory_save(memory_type: str, title: str, body: str, project: str = '', source: str = 'manual', confidence: float = 0.8, tags: list[str] | None = None) -> dict:
    return tools.memory_write_handler(memory_type=memory_type, title=title, body=body, project=project, source=source, confidence=confidence, tags=tags)


@mcp.tool()
def memory_read(memory_id: str) -> dict:
    return tools.memory_get_tool(cfg, memory_id)


@mcp.tool()
def memory_update(memory_id: str, expected_hash: str, body: str | None = None, title: str | None = None, project: str | None = None) -> dict:
    return tools.memory_update_handler(memory_id=memory_id, expected_hash=expected_hash, body=body, title=title, project=project)


@mcp.tool()
def memory_delete(memory_id: str, expected_hash: str) -> dict:
    """Versioned soft archive; disabled until explicitly approved."""
    if not cfg.write.get('allow_delete', False):
        return {'ok': False, 'error': 'delete disabled'}
    return tools.memory_update_handler(memory_id=memory_id, expected_hash=expected_hash, status='archived', reason='central soft delete')


@mcp.tool()
def session_upload(agent_id: str, session_id: str, session: dict, after_message_id: int, messages: list[dict]) -> dict:
    """Accept the exact OptimusPrime uploader payload and durable acknowledgement."""
    return upload_messages(cfg, agent_id, session_id, messages, session=session, after_message_id=after_message_id)


@mcp.tool()
def session_search(query: str, limit: int = 20) -> dict:
    return tools.history_search_tool(cfg, query, limit=limit)


@mcp.tool()
def project_search(query: str = '', limit: int = 20) -> dict:
    result = projects.list_projects(cfg.projects_db)
    term = query.casefold().strip()
    result['projects'] = [p for p in result.get('projects', []) if term in (p.get('name', '') + ' ' + p.get('summary', '')).casefold()][:max(1, min(limit, 100))]
    return result


@mcp.tool()
def memory_status() -> dict:
    paths = {'vault': cfg.vault_root, 'ledger': cfg.ledger_path, 'rag': cfg.local_rag_db,
             'projects': cfg.projects_db, 'manifest': cfg.indexer['manifest_path']}
    result = {'ok': True, 'paths': {k: {'exists': Path(v).exists()} for k, v in paths.items()},
              'state_db': 'not centralized', 'index_on_write': cfg.write['index_after_write'],
              'worker': 'not started'}
    if Path(cfg.indexer['manifest_path']).exists() and cfg.indexer.get('embedder_url'):
        try:
            result['indexer'] = tools._get_indexer(cfg).status()
        except Exception as exc:
            result['indexer'] = {'status': 'error', 'error': type(exc).__name__}
    return result


@mcp.tool()
def memory_extract(max_items: int = 20) -> dict:
    """Opt-in bounded mc-extract invocation; no scheduler or state.db."""
    from memory_center.central_extraction import extract_uploaded
    return extract_uploaded(cfg, max_items=max_items)


@mcp.tool()
def memory_index(max_items: int = 20) -> dict:
    """Only drain already queued new/modified notes; never scan the vault."""
    if not cfg.indexer.get('embedder_url'):
        return {'ok': False, 'error': 'indexer not configured'}
    try:
        return tools._get_indexer(cfg).drain(max_items=max(1, min(max_items, 50)), scan=False)
    except Exception as exc:
        return {'ok': False, 'error': type(exc).__name__}


# The exact registered Hermes names accepted by remote_client.tool(). Secret
# tools are deliberately absent. No arbitrary module/attribute dispatch.
BRIDGE = {
    'vault_search': tools.vault_search_handler,
    'memory_write': tools.memory_write_handler,
    'memory_update': tools.memory_update_handler,
    'memory_propose': tools.memory_propose_handler,
    'memory_get': tools.memory_get_handler,
    'history_search': lambda **kw: tools.history_search_tool(cfg, **kw),
    'project_create': tools.project_create_handler,
    'project_update': tools.project_update_handler,
    'project_milestone': tools.project_milestone_handler,
    'project_decision': tools.project_decision_handler,
    'project_get': tools.project_get_handler,
    'project_list': tools.project_list_handler,
    'memory_search': memory_search, 'semantic_search': semantic_search, 'memory_save': memory_save,
    'memory_read': memory_read, 'memory_delete': memory_delete,
    'session_upload': session_upload, 'session_search': session_search,
    'project_search': project_search, 'memory_status': memory_status,
    'memory_index': memory_index, 'memory_extract': memory_extract,
    'routine_run': routine_run,
}


def _validated_arguments(fn, payload):
    if not isinstance(payload, dict):
        raise ValueError('JSON object required')
    if fn is BRIDGE['history_search']:
        allowed = {'query', 'limit', 'include_transcripts'}
        if not payload.keys() <= allowed or not payload.get('query'):
            raise ValueError('invalid history_search arguments')
        return payload
    sig = inspect.signature(fn)
    bound = sig.bind(**payload)
    for name, val in bound.arguments.items():
        annotation = sig.parameters[name].annotation
        if annotation is int and (not isinstance(val, int) or isinstance(val, bool)):
            raise ValueError('invalid integer argument')
        if annotation is str and not isinstance(val, str):
            raise ValueError('invalid string argument')
    return payload


async def tool_bridge(request):
    name = request.path_params['name']
    fn = BRIDGE.get(name)
    if fn is None:
        return JSONResponse({'ok': False, 'error': 'unknown tool'}, status_code=404)
    try:
        if int(request.headers.get('content-length', '0')) > 1000000:
            return JSONResponse({'ok': False, 'error': 'payload too large'}, status_code=413)
        payload = await request.json()
        result = fn(**_validated_arguments(fn, payload))
        return JSONResponse(result)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        return JSONResponse({'ok': False, 'error': type(exc).__name__}, status_code=400)
    except Exception as exc:
        return JSONResponse({'ok': False, 'error': type(exc).__name__}, status_code=500)


def _dashboard_endpoint(fn):
    async def endpoint(request):
        try:
            kw = {}
            for name, param in inspect.signature(fn).parameters.items():
                raw = request.query_params.get(name)
                if raw is None:
                    continue
                default = param.default
                if isinstance(default, bool):
                    if raw.lower() not in ('true', 'false', '1', '0'):
                        raise ValueError('invalid boolean')
                    kw[name] = raw.lower() in ('true', '1')
                elif isinstance(default, int):
                    kw[name] = int(raw)
                    if not 1 <= kw[name] <= 1000:
                        raise ValueError('invalid limit')
                else:
                    kw[name] = raw
            return JSONResponse(fn(**kw))
        except (ValueError, TypeError):
            return JSONResponse({'ok': False, 'error': 'invalid query'}, status_code=422)
        except Exception as exc:
            return JSONResponse({'ok': False, 'error': type(exc).__name__}, status_code=500)
    return endpoint


class BearerGate:
    def __init__(self, app):
        self.app = app
        token_file = os.environ.get('MEMORY_CENTER_TOKEN_FILE', '')
        self.token = (Path(token_file).read_text(encoding='utf-8').strip() if token_file else os.environ.get('MEMORY_CENTER_TOKEN', '').strip())
        if not self.token or '\n' in self.token or '\r' in self.token:
            raise RuntimeError('MEMORY_CENTER_TOKEN required')

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http':
            auth = dict(scope.get('headers', [])).get(b'authorization', b'').decode('utf-8', 'replace')
            if not hmac.compare_digest(auth, 'Bearer ' + self.token):
                await JSONResponse({'error': 'unauthorized'}, status_code=401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


mcp_app = mcp.streamable_http_app()
# Internal routes are /api/... when mounted at /memory-center on port 8090.
for path, fn in dashboard_api.router.routes:
    mcp_app.routes.insert(0, Route('/api' + path, _dashboard_endpoint(
        central_history if path == '/history' else dashboard_search if path == '/search' else fn)))
mcp_app.routes.insert(0, Route('/tools/{name}', tool_bridge, methods=['POST']))
mcp_app.routes.insert(0, Route('/api/tools/{name}', tool_bridge, methods=['POST']))
# Compatibility with existing dashboard remote_client: /<path> (no /api prefix).
for path, fn in dashboard_api.router.routes:
    mcp_app.routes.insert(0, Route(path, _dashboard_endpoint(
        central_history if path == '/history' else dashboard_search if path == '/search' else fn)))
app = BearerGate(mcp_app)

if __name__ == '__main__':
    raise SystemExit('Use the consolidated_gateway:app service on port 8090')
