import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

from memory_center import session_upload


def test_agent_identity_preserves_default_and_namespaces_profile():
    assert session_upload.agent_identity('optimusprime', 'default') == 'optimusprime'
    assert session_upload.agent_identity('optimusprime', 'raspicoder') == 'optimusprime:raspicoder'
    for base, profile in [('bad/name', 'default'), ('optimusprime', '../escape'), ('', 'raspicoder')]:
        try:
            session_upload.agent_identity(base, profile)
        except ValueError:
            pass
        else:
            raise AssertionError('unsafe identity accepted')


def test_incremental_checkpoint_and_retry(tmp_path):
    db = tmp_path / 'state.db'
    conn = sqlite3.connect(db)
    conn.executescript('CREATE TABLE sessions(id TEXT PRIMARY KEY, title TEXT); CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, timestamp REAL); INSERT INTO sessions VALUES ("s1", "Test"); INSERT INTO messages VALUES (1,"s1","user","hello",1); INSERT INTO messages VALUES (2,"s1","assistant","answer",2);')
    conn.close()
    checkpoint = tmp_path / 'checkpoint.json'
    with patch.object(session_upload.remote_client, 'enabled', return_value=True), patch.object(session_upload.remote_client, '_request', side_effect=OSError('offline')):
        assert not session_upload.upload(db, checkpoint, 'agent-1', 's1')['ok']
    assert not checkpoint.exists()
    sent = []
    with patch.object(session_upload.remote_client, 'enabled', return_value=True), patch.object(session_upload.remote_client, '_request', side_effect=lambda method, path, payload: sent.append((path, payload)) or {'ok': True, 'last_message_id': 2}):
        assert session_upload.upload(db, checkpoint, 'agent-1', 's1')['ok']
        assert session_upload.upload(db, checkpoint, 'agent-1', 's1')['uploaded'] == 0
    assert len(sent) == 1
    assert sent[0][0] == 'tools/session_upload'
    assert [m['message_id'] for m in sent[0][1]['messages']] == [1, 2]
    assert json.loads(checkpoint.read_text())['agent-1:s1'] == 2
    assert sqlite3.connect(db).execute('PRAGMA query_only').fetchone() is not None


def test_remote_hook_does_not_fall_back_to_local_search(tmp_path):
    from memory_center import hooks, remote_client
    from memory_center.config import Config
    cfg = Config(enabled=True)
    with patch.object(hooks, '_cfg', return_value=cfg), patch.object(remote_client, 'enabled', return_value=True), patch.object(remote_client, 'tool', side_effect=OSError('offline')), patch.object(hooks, '_sync_native'), patch.object(hooks, '_secret_precheck'), patch.object(hooks.tools, 'vault_search', side_effect=AssertionError('local fallback')):
        assert hooks.pre_llm_call(user_message='remote fact') == ''


def test_remote_post_hook_never_queues_local_extraction(tmp_path):
    from memory_center import hooks, remote_client
    from memory_center.config import Config
    from memory_center import extraction
    cfg = Config(enabled=True)
    cfg.automatic_extraction['enabled'] = True
    with patch.object(hooks, '_cfg', return_value=cfg), patch.object(remote_client, 'enabled', return_value=True), patch.object(hooks, '_archive_tick', side_effect=AssertionError('local archive')), patch.object(extraction, 'enqueue_turn', side_effect=AssertionError('local extraction')):
        hooks.post_llm_call(session_id='s1', user_message='fact')


def test_remote_registration_routes_shared_write(tmp_path):
    import importlib.util
    from memory_center import remote_client
    spec = importlib.util.spec_from_file_location('memory_center_plugin_test', str(Path(__file__).parents[1] / '__init__.py'), submodule_search_locations=[str(Path(__file__).parents[1])])
    import sys
    assert spec is not None and spec.loader is not None
    plugin = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = plugin
    spec.loader.exec_module(plugin)
    plugin._config = type('Cfg', (), {'enabled': True})()
    handler = plugin._wrap(plugin.tools.memory_write_tool)
    plugin_remote = importlib.import_module(spec.name + '.memory_center.remote_client')
    with patch.object(plugin_remote, 'enabled', return_value=True), patch.object(plugin_remote, 'tool', return_value={'ok': True}) as remote:
        assert json.loads(handler({'body': 'fact'}))['ok']
        remote.assert_called_once_with('memory_write', {'body': 'fact'})


def test_upload_dispatch_returns_without_waiting_for_network(tmp_path):
    import threading
    from memory_center import hooks, remote_client, session_upload
    from memory_center.config import Config
    entered = threading.Event()
    release = threading.Event()
    def slow_upload(*args, **kwargs):
        entered.set()
        release.wait(2)
        return {'ok': False, 'error': 'offline'}
    cfg = Config(enabled=True)
    try:
        with patch.object(hooks, '_cfg', return_value=cfg), patch.object(remote_client, 'enabled', return_value=True), patch.dict('os.environ', {'MEMORY_CENTER_SESSION_UPLOAD': '1', 'MEMORY_CENTER_AGENT_ID': 'agent-1'}), patch.object(session_upload, 'upload', side_effect=slow_upload) as upload:
            hooks.post_llm_call(session_id='s1')
            assert entered.wait(1)
            hooks.post_llm_call(session_id='s1')
            assert upload.call_count == 1
    finally:
        release.set()


def test_remote_recall_hook_uses_lexical_first(tmp_path):
    from memory_center import hooks, remote_client
    from memory_center.config import Config
    cfg = Config(enabled=True)
    cfg.pre_llm['enabled'] = True
    old = hooks._cfg
    hooks._cfg = lambda: cfg
    try:
        with patch.object(remote_client, 'enabled', return_value=True), patch.object(remote_client, 'tool', return_value={'ok': True, 'results': [{'title': 'Found', 'snippet': 'remote fact', 'source': 'memory', 'score': 1}]}) as call, patch.object(hooks, '_sync_native'), patch.object(hooks, '_secret_precheck'):
            out = hooks.pre_llm_call(user_message='remote fact')
        assert 'remote fact' in str(out)
        assert call.call_args.args[0] == 'vault_search'
    finally:
        hooks._cfg = old
