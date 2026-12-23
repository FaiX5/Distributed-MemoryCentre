"""Existing five Megamind tools + Memory Center on one authenticated MCP app.

Import the existing implementations; do not create a second copy of the data
or reimplement the tools. The Memory Center HTTP API stays mounted for the
existing dashboard/plugin client.
"""
from contextlib import asynccontextmanager
import hmac
import ipaddress
import json
import sys
from pathlib import Path
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount

sys.path.insert(0, str(Path(__file__).resolve().parent / "megamind_servers"))
import mcp_tools_server as model_gateway
import central_backend

ALLOWED_NETS = tuple(ipaddress.ip_network(n) for n in
                     ("10.10.10.0/24", "100.64.0.0/10", "127.0.0.0/8"))

class ClientAllowlist(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        try:
            address = ipaddress.ip_address(request.client.host if request.client else "")
        except ValueError:
            return JSONResponse({"error": "forbidden"}, status_code=403)
        if not any(address in network for network in ALLOWED_NETS):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        return await call_next(request)

mcp = model_gateway.mcp
for tool in central_backend.mcp._tool_manager.list_tools():
    mcp.add_tool(tool.fn, name=tool.name, title=tool.title,
                 description=tool.description, annotations=tool.annotations)

_inner = mcp.streamable_http_app()
_inner.add_middleware(ClientAllowlist)
model_lifespan = _inner.router.lifespan_context
memory_lifespan = central_backend.mcp_app.router.lifespan_context

@asynccontextmanager
async def combined_lifespan(application):
    async with model_lifespan(application):
        async with memory_lifespan(central_backend.mcp_app):
            yield

_inner.router.lifespan_context = combined_lifespan
_inner.routes.append(Mount("/memory-center", app=central_backend.app))
# Retain pre-cutover unauthenticated access to only the five existing model
# tools until every existing client can be restarted with bearer credentials.
# Memory Center tool calls always require the bearer; the dashboard API is
# separately bearer-gated by central_backend.app.
class ToolGate:
    LEGACY_TOOLS = frozenset({"chat", "embed", "transcribe", "synth", "ocr"})
    PUBLIC_METHODS = frozenset({"initialize", "notifications/initialized", "ping", "tools/list"})

    def __init__(self, inner):
        self.inner = inner
        self.token = central_backend.BearerGate(inner).token

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.inner(scope, receive, send)
        auth = dict(scope.get("headers", [])).get(b"authorization", b"").decode("utf-8", "replace")
        if hmac.compare_digest(auth, "Bearer " + self.token):
            return await self.inner(scope, receive, send)
        path = scope.get("path", "")
        method = scope.get("method", "")
        if path != "/mcp":
            return await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
        if method in ("GET", "DELETE"):
            return await self.inner(scope, receive, send)
        if method != "POST":
            return await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
        try:
            request = Request(scope, receive)
            body = await request.body()
            if len(body) > 1000000:
                raise ValueError("request too large")
            message = json.loads(body)
            calls = message if isinstance(message, list) else [message]
            if not calls or not all(isinstance(item, dict) and (
                item.get("method") in self.PUBLIC_METHODS or
                (item.get("method") == "tools/call" and
                 isinstance(item.get("params"), dict) and
                 item["params"].get("name") in self.LEGACY_TOOLS)
            ) for item in calls):
                raise ValueError("authenticated tool required")
        except (ValueError, TypeError):
            return await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
        sent = False
        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()
        return await self.inner(scope, replay, send)

app = ToolGate(_inner)
