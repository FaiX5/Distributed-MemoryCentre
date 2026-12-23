"""Staging-only import adapter for dashboard/plugin_api.py; not FastAPI."""
class APIRouter:
    def __init__(self, **kwargs):
        self.routes = []
    def get(self, path):
        def decorate(fn):
            self.routes.append((path, fn))
            return fn
        return decorate

def Query(default=None, **kwargs):
    return default

class Request:
    pass
