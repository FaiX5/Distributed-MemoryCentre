"""Standalone isolated remote routine assertions without pytest dependency."""
import importlib.util
import tempfile
from pathlib import Path

spec = importlib.util.spec_from_file_location('remote_tests', Path(__file__).with_name('test_remote_routine.py'))
assert spec and spec.loader
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.test_off_is_deferred_without_local_worker()
module.test_bounded_remote_requests_and_no_local_fallback()
module.test_failure_defers_without_running_local_worker()
with tempfile.TemporaryDirectory() as directory:
    module.test_archive_idle_flush_uses_read_only_session_tail(Path(directory))
print('4 isolated tests passed')
