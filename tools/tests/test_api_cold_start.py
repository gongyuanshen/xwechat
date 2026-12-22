"""Tests for tiered router mounting and cold-start behavior in wechat_decrypt_tool.api."""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import subprocess
import sys

from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
import pytest

from wechat_decrypt_tool import api


def test_cold_import_defers_heavy_secondary_subsystems():
    """Fresh process importing api.py serves /api/health 200 without importing heavy subsystems."""
    code = r"""
import asyncio, json, sys

from wechat_decrypt_tool import api

heavy = [
    "wechat_decrypt_tool.routers.ai_agent",
    "wechat_decrypt_tool.routers.wrapped",
    "wechat_decrypt_tool.routers.chat_export",
    "wechat_decrypt_tool.routers.sns_export",
    "wechat_decrypt_tool.routers.chat_minutes",
    "wechat_decrypt_tool.routers.chat_media",
    "wechat_decrypt_tool.chat_export_service",
    "wechat_decrypt_tool.voice_transcription",
    "wechat_decrypt_tool.snapshot_refresh",
    "deepagents",
    "langchain_openai",
]
loaded_before = [m for m in heavy if m in sys.modules]

async def probe():
    status = None
    body = []
    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}
    async def send(msg):
        nonlocal status
        if msg["type"] == "http.response.start":
            status = msg["status"]
        elif msg["type"] == "http.response.body":
            body.append(msg.get("body", b""))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/health",
        "raw_path": b"/api/health",
        "query_string": b"",
        "headers": [(b"host", b"127.0.0.1:10392")],
        "client": ("127.0.0.1", 51234),
        "server": ("127.0.0.1", 10392),
        "app": api.app,
    }
    await api.app(scope, receive, send)
    return status, json.loads(b"".join(body).decode("utf-8"))

status, payload = asyncio.run(probe())
loaded_after_health = [m for m in heavy if m in sys.modules]
schema = api.app.openapi()
print(json.dumps({
    "status": status,
    "payload_status": payload.get("status"),
    "loaded_before": loaded_before,
    "loaded_after_health": loaded_after_health,
    "all_loaded_after_openapi": api._lazy_router_registry.all_loaded,
    "openapi_path_count": len(schema.get("paths", {})),
    "has_wrapped_in_openapi": "/api/wrapped/annual/meta" in schema.get("paths", {}),
    "has_ai_agent_in_openapi": "/api/ai/agent/threads" in schema.get("paths", {}),
    "has_chat_export_in_openapi": "/api/chat/exports" in schema.get("paths", {}),
    "has_chat_send_in_openapi": "/api/chat/send/status" in schema.get("paths", {}),
}))
"""
    env = dict(os.environ, WECHAT_TOOL_ENABLE_CONSOLE_LOG="0")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True)
    result = json.loads(proc.stdout.strip().splitlines()[-1])
    assert result["status"] == 200
    assert result["payload_status"] == "healthy"
    assert result["loaded_before"] == []
    assert result["loaded_after_health"] == []
    assert result["all_loaded_after_openapi"] is True
    assert result["openapi_path_count"] >= 300
    assert result["has_wrapped_in_openapi"] is True
    assert result["has_ai_agent_in_openapi"] is True
    assert result["has_chat_export_in_openapi"] is True
    assert result["has_chat_send_in_openapi"] is True


def test_every_lazy_router_route_matches_its_configured_prefix():
    """Every route across all 38 lazy specs must map back to its exact spec."""
    reg = api._lazy_router_registry
    assert len(reg.specs) == 38
    mismatches = []
    route_count = 0
    for spec in reg.specs:
        router = spec.loader()
        staging = APIRouter(route_class=api.app.router.route_class)
        kwargs: dict[str, object] = {}
        if spec.include_prefix:
            kwargs["prefix"] = spec.include_prefix
        if spec.include_tags:
            kwargs["tags"] = list(spec.include_tags)
        staging.include_router(router, **kwargs)
        for route in staging.routes:
            path = getattr(route, "path", "")
            if not path:
                continue
            route_count += 1
            sample = path.replace("{source:path}", "a/b").replace("{", "").replace("}", "")
            matched = reg.match_spec(api._normalize_route_path(sample))
            if matched is not spec:
                mismatches.append((spec.name, path, matched.name if matched else None))
    assert route_count >= 350
    assert mismatches == []


def test_lazy_router_mounts_before_spa_ui_catchall_on_first_request(tmp_path):
    """Deferred routes must be inserted ahead of the `/` SPA catch-all mount."""
    (tmp_path / "index.html").write_text("<html><body>spa</body></html>", encoding="utf-8")
    load_calls = 0

    def load_demo() -> APIRouter:
        nonlocal load_calls
        load_calls += 1
        router = APIRouter()

        @router.get("/api/demo/ping")
        def ping():
            return {"ok": True, "source": "lazy"}

        return router

    test_app = FastAPI()
    specs = (api._LazyRouterSpec("demo", ("/api/demo",), load_demo),)
    registry = api._LazyRouterRegistry(test_app, specs)
    test_app.add_middleware(api._LazyRouterMiddleware, registry=registry)
    test_app.mount("/", api._SPAStaticFiles(directory=str(tmp_path), html=True), name="ui")

    with TestClient(test_app) as client:
        # SPA homepage still works without loading the deferred API router.
        home = client.get("/")
        assert home.status_code == 200 and "spa" in home.text
        assert load_calls == 0

        # First request to /api/demo/ping loads and mounts before the `ui` catch-all.
        first = client.get("/api/demo/ping")
        assert first.status_code == 200
        assert first.json() == {"ok": True, "source": "lazy"}
        assert load_calls == 1

        # Subsequent request reuses already-mounted route without reloading.
        second = client.get("/api/demo/ping")
        assert second.status_code == 200
        assert load_calls == 1

        # Verify route order keeps the `ui` mount last.
        assert getattr(test_app.router.routes[-1], "name", None) == "ui"


def test_lazy_router_import_error_propagates_without_hiding_or_caching_broken_state():
    """Import/load failures must surface clearly and leave the spec unloaded."""
    attempts = 0
    should_fail = True

    def flaky_loader() -> APIRouter:
        nonlocal attempts
        attempts += 1
        if should_fail:
            raise ImportError("synthetic missing dependency")
        router = APIRouter()

        @router.get("/api/broken/ping")
        def ping():
            return {"recovered": True}

        return router

    test_app = FastAPI()
    spec = api._LazyRouterSpec("broken", ("/api/broken",), flaky_loader)
    registry = api._LazyRouterRegistry(test_app, (spec,))
    test_app.add_middleware(api._LazyRouterMiddleware, registry=registry)

    client = TestClient(test_app, raise_server_exceptions=True)
    with pytest.raises(ImportError, match="synthetic missing dependency"):
        client.get("/api/broken/ping")
    assert spec.loaded is False
    assert attempts == 1

    should_fail = False
    recovered = client.get("/api/broken/ping")
    assert recovered.status_code == 200
    assert recovered.json() == {"recovered": True}
    assert spec.loaded is True
    assert attempts == 2


def test_ui_assets_unavailable_error_returns_503():
    """UiAssetsUnavailableError raised by a lazy route still produces HTTP 503 JSON."""
    from wechat_decrypt_tool.chat_export_service import UiAssetsUnavailableError

    def load_failing() -> APIRouter:
        router = APIRouter()

        @router.get("/api/export-check")
        def fail_assets():
            raise UiAssetsUnavailableError("missing emoji map")

        return router

    test_app = FastAPI()
    registry = api._LazyRouterRegistry(
        test_app, (api._LazyRouterSpec("export_check", ("/api/export-check",), load_failing),)
    )
    test_app.add_middleware(api._LazyRouterMiddleware, registry=registry)

    client = TestClient(test_app)
    resp = client.get("/api/export-check")
    assert resp.status_code == 503
    assert resp.json() == {"detail": "missing emoji map", "type": "UiAssetsUnavailableError"}


def test_lazy_loaders_use_static_imports_for_pyinstaller_discovery():
    """Every lazy loader function in api.py must use static ImportFrom for PyInstaller."""
    api_path = Path(api.__file__)
    tree = ast.parse(api_path.read_text(encoding="utf-8"))
    loaders = {
        node.name: node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name.startswith("_load_") and node.name.endswith("_router")
    }
    assert len(loaders) == len(api._lazy_router_registry.specs)
    for name, fn in loaders.items():
        imports = [n for n in ast.walk(fn) if isinstance(n, ast.ImportFrom)]
        assert imports, f"Loader {name} must contain a static ImportFrom for PyInstaller discovery"
        assert any((imp.module or "").startswith("routers.") for imp in imports), name
        calls = [
            n for n in ast.walk(fn)
            if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "import_module"
        ]
        assert not calls, f"Loader {name} must not hide router imports behind dynamic import_module"


def test_lazy_router_honors_app_dependency_overrides():
    """Lazy-mounted routers must honor app.dependency_overrides identically to eager routers."""
    from fastapi import Depends

    def original_dep():
        return "original"

    def load_dep_router() -> APIRouter:
        router = APIRouter()

        @router.get("/api/override-check")
        def check(val: str = Depends(original_dep)):
            return {"value": val}

        return router

    test_app = FastAPI()
    registry = api._LazyRouterRegistry(
        test_app, (api._LazyRouterSpec("override_check", ("/api/override-check",), load_dep_router),)
    )
    test_app.add_middleware(api._LazyRouterMiddleware, registry=registry)

    client = TestClient(test_app)
    assert client.get("/api/override-check").json() == {"value": "original"}
    test_app.dependency_overrides[original_dep] = lambda: "overridden"
    try:
        assert client.get("/api/override-check").json() == {"value": "overridden"}
    finally:
        test_app.dependency_overrides.clear()


def test_real_app_lazy_subsystems_respond_without_route_miss(tmp_path, monkeypatch):
    """Tier 1 and representative Tier 2 endpoints resolve to real handlers on first request."""
    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setenv("WECHAT_TOOL_DATA_DIR", str(tmp_path / "data"))
    client = TestClient(api.app, base_url="http://127.0.0.1:10392", client=("127.0.0.1", 51234))
    endpoints = [
        ("/api/health", None),
        ("/api/app-lock/status", None),
        ("/api/chat/accounts", None),
        ("/api/system/platform", "system"),
        ("/api/wrapped/annual/meta", "wrapped"),
        ("/api/chat/exports", "chat_export"),
        ("/api/chat/calls", "call_history"),
        ("/api/chat/send/status", "chat_send"),
        ("/api/ai/settings", "ai"),
        ("/api/ai/agent/threads", "ai_agent"),
        ("/mcp/skill", "mcp"),
    ]
    for endpoint, spec_name in endpoints:
        resp = client.get(endpoint)
        is_route_miss = resp.status_code == 404 and resp.headers.get("content-type", "").startswith("application/json") and resp.json() == {"detail": "Not Found"}
        assert not is_route_miss, f"{endpoint} missed route resolution: {resp.status_code} {resp.text}"
        if spec_name is not None:
            assert api._lazy_router_registry._specs_by_name[spec_name].loaded is True
