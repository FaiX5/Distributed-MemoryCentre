import importlib.util
import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'scripts' / 'remote_routine.py'
spec = importlib.util.spec_from_file_location('remote_routine', SOURCE)
routine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(routine)


def test_off_is_deferred_without_local_worker():
    with patch.object(routine.remote_client, 'enabled', return_value=False):
        assert routine.run('index')['status'] == 'deferred'


def test_bounded_remote_requests_and_no_local_fallback():
    sent = []
    with patch.object(routine.remote_client, 'enabled', return_value=True), \
         patch.object(routine.remote_client, '_request', side_effect=lambda method, path, data: sent.append((method, path, data)) or {'ok': True, 'status': 'ok'}), \
         patch.dict('os.environ', {'MEMORY_CENTER_SESSION_UPLOAD': '0'}):
        assert routine.run('index')['ok']
        assert routine.run('extract')['ok']
    assert len(sent) == 3
    assert all(method == 'POST' and path == 'tools/routine_run' for method, path, _ in sent)
    assert [data['profile'] for _, _, data in sent] == ['default', 'default', 'raspicoder']
    assert all(data['max_jobs'] <= 50 and data['max_seconds'] <= 780 for _, _, data in sent)


def test_failure_defers_without_running_local_worker():
    with patch.object(routine.remote_client, 'enabled', return_value=True), \
         patch.object(routine.remote_client, '_request', side_effect=OSError('offline')), \
         patch.dict('os.environ', {'MEMORY_CENTER_SESSION_UPLOAD': '0'}):
        result = routine.run('archive')
    assert result['status'] == 'deferred'
    assert len(result['remote']) == 2


def test_archive_idle_flush_uses_read_only_session_tail(tmp_path):
    home = tmp_path / '.hermes'
    home.mkdir()
    db = sqlite3.connect(home / 'state.db')
    db.executescript('CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT); INSERT INTO messages VALUES (1,"idle"),(2,"idle");')
    db.close()
    calls = []
    with patch.dict('os.environ', {'MEMORY_CENTER_CLIENT_HOME': str(home), 'MEMORY_CENTER_AGENT_ID': 'pi'}), \
         patch.object(routine.session_upload, 'upload', side_effect=lambda *a, **kw: calls.append(a) or {'ok': True, 'uploaded': 2}):
        result = routine.flush('default')
    assert result['uploaded'] == 2
    assert calls[0][3] == 'idle'
    assert not (home / 'memory-center').exists()


def test_missing_remote_status_is_deferred():
    with patch.object(routine.remote_client, 'enabled', return_value=True), \
         patch.object(routine.remote_client, '_request', return_value={'ok': True}), \
         patch.dict('os.environ', {'MEMORY_CENTER_SESSION_UPLOAD': '0'}):
        assert routine.run('index')['status'] == 'deferred'


def test_archive_backlog_is_not_success():
    with patch.object(routine.remote_client, 'enabled', return_value=True), \
         patch.object(routine.remote_client, '_request', return_value={'ok': True, 'status': 'ok'}), \
         patch.object(routine, 'flush', return_value={'uploaded': 50, 'pending_sessions': 1}), \
         patch.dict('os.environ', {'MEMORY_CENTER_SESSION_UPLOAD': '1', 'MEMORY_CENTER_AGENT_ID': 'pi'}):
        assert routine.run('archive')['status'] == 'deferred'


def test_flush_reports_unfinished_batch(tmp_path):
    home = tmp_path / '.hermes'
    home.mkdir()
    db = sqlite3.connect(home / 'state.db')
    db.executescript('CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT); INSERT INTO messages VALUES (1,"idle"),(2,"idle");')
    db.close()
    checkpoint = home / 'memory-center' / 'upload-checkpoint.json'

    def partial(*args, **kwargs):
        checkpoint.parent.mkdir(parents=True, exist_ok=True)
        checkpoint.write_text(json.dumps({'pi:idle': 1}))
        return {'ok': True, 'uploaded': 1}

    with patch.dict('os.environ', {'MEMORY_CENTER_CLIENT_HOME': str(home), 'MEMORY_CENTER_AGENT_ID': 'pi'}, clear=True), \
         patch.object(routine.session_upload, 'upload', side_effect=partial):
        result = routine.flush('default')
    assert result['pending_batches'] == 1


def test_flush_uses_profile_checkpoint_identity_and_config(tmp_path):
    home = tmp_path / '.hermes'
    profile = home / 'profiles' / 'raspicoder'
    profile.mkdir(parents=True)
    db = sqlite3.connect(profile / 'state.db')
    db.executescript('CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT); INSERT INTO messages VALUES (1,"idle");')
    db.close()
    calls = []
    with patch.dict('os.environ', {'MEMORY_CENTER_CLIENT_HOME': str(home), 'MEMORY_CENTER_AGENT_ID': 'pi'}, clear=True), \
         patch.object(routine.session_upload, 'upload', side_effect=lambda *a, **kw: calls.append((a, kw)) or {'ok': True, 'uploaded': 1}):
        routine.flush('raspicoder')
    args, kwargs = calls[0]
    assert args[1] == profile / 'memory-center' / 'upload-checkpoint.json'
    assert args[2] == 'pi:raspicoder'
    assert kwargs['cfg'].profile == 'raspicoder'

