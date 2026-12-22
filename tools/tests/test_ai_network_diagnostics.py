"""Tests for read-only loopback, system proxy / TUN, and target endpoint AI diagnostics (Item 32 / F8)."""
from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import socket
import threading
from types import SimpleNamespace

from fastapi.testclient import TestClient
import httpx
import pytest

from wechat_decrypt_tool.ai.providers import (
    ModelService,
    diagnose_network_connectivity,
    sanitize_endpoint_url,
    sanitize_proxy_url,
)
from wechat_decrypt_tool.ai.storage import AIStore


def _free_closed_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/api/health":
            body = b'{"status":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_HEAD(self):  # noqa: N802
        self.send_response(200)
        self.end_headers()

    def log_message(self, format, *args):  # noqa: A002
        return


@pytest.fixture
def live_health_server():
    server = HTTPServer(("127.0.0.1", 0), _HealthHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}/api/health", port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_sanitize_proxy_url_redacts_credentials_queries_and_malformed_inputs():
    sanitized, redacted = sanitize_proxy_url("http://alice:SuperSecret99@127.0.0.1:7890/path?token=leaked#frag")
    assert sanitized == "http://***@127.0.0.1:7890"
    assert redacted is True
    assert "alice" not in sanitized and "SuperSecret99" not in sanitized and "leaked" not in sanitized

    sanitized_pw_at, redacted_at = sanitize_proxy_url("socks5://bob:p@ss:word@127.0.0.1:1080")
    assert sanitized_pw_at == "socks5://***@127.0.0.1:1080"
    assert redacted_at is True
    assert "bob" not in sanitized_pw_at and "word" not in sanitized_pw_at

    schemeless, redacted_bare = sanitize_proxy_url("corpuser:corpsecret@proxy.internal:8080")
    assert schemeless == "***@proxy.internal:8080"
    assert redacted_bare is True
    assert "corpuser" not in schemeless and "corpsecret" not in schemeless

    malformed, redacted_bad = sanitize_proxy_url("http://secretuser:secretpass@:notaport?k=v")
    assert redacted_bad is True
    assert "secretuser" not in malformed and "secretpass" not in malformed and "k=v" not in malformed

    clean_ep = sanitize_endpoint_url("https://api.example.com:8443/v1/models?api_key=sk-nope#x")
    assert clean_ep == "https://api.example.com:8443/v1/models"


def test_unreachable_http_proxy_with_credentials_detects_loopback_interception_without_leaks(live_health_server):
    health_url, _ = live_health_server
    dead_proxy_port = _free_closed_loopback_port()
    env_before = dict(os.environ)

    proxy_user = "proxyadmin_unique"
    proxy_pass = "VerySecretProxyPwd_8848"
    api_key = "sk-live-never-leak-key-7777"

    report = asyncio.run(
        diagnose_network_connectivity(
            loopback_url=health_url,
            env={
                "HTTP_PROXY": f"http://{proxy_user}:{proxy_pass}@127.0.0.1:{dead_proxy_port}",
                "HTTPS_PROXY": f"http://{proxy_user}:{proxy_pass}@127.0.0.1:{dead_proxy_port}",
                "NO_PROXY": "localhost",  # Deliberately omits 127.0.0.1!
            },
            system_proxies={},
            net_if_addrs_fn=lambda: {},
            resolver=lambda host, _port: ["127.0.0.1"] if host == "localhost" else [],
            timeout=2.0,
            extra_secrets=(api_key,),
        )
    )

    assert dict(os.environ) == env_before  # Strictly read-only: never mutates env.
    assert report["read_only"] is True
    assert report["model_inference_called"] is False
    assert report["overall_status"] == "error"
    assert report["loopback"]["direct_reachable"] is True
    assert report["loopback"]["would_use_proxy"] is True
    assert report["loopback"]["bypassed_by_no_proxy"] is False
    assert report["loopback"]["status"] == "proxy_intercepted_unreachable"
    assert report["loopback"]["intercepting_source"] == "HTTP_PROXY"
    assert report["loopback"]["intercepting_proxy"] == f"http://***@127.0.0.1:{dead_proxy_port}"
    assert report["loopback"]["proxy_probe"]["ok"] is False
    assert report["proxy_env"]["no_proxy_covers_loopback"] is False

    http_var = next(item for item in report["proxy_env"]["variables"] if item["name"] == "HTTP_PROXY")
    assert http_var["present"] is True
    assert http_var["credentials_redacted"] is True
    assert http_var["value"] == f"http://***@127.0.0.1:{dead_proxy_port}"
    assert any("NO_PROXY" in tip and "127.0.0.1" in tip for tip in report["tips"])

    serialized = json.dumps(report, ensure_ascii=False)
    assert proxy_user not in serialized
    assert proxy_pass not in serialized
    assert api_key not in serialized


def test_no_proxy_covering_loopback_bypasses_proxy_cleanly(live_health_server):
    health_url, _ = live_health_server
    dead_proxy_port = _free_closed_loopback_port()

    for no_proxy in ("127.0.0.1,localhost,::1", "127.0.0.0/8,localhost"):
        report = asyncio.run(
            diagnose_network_connectivity(
                loopback_url=health_url,
                env={
                    "HTTP_PROXY": f"http://127.0.0.1:{dead_proxy_port}",
                    "NO_PROXY": no_proxy,
                },
                system_proxies={},
                net_if_addrs_fn=lambda: {},
                resolver=lambda host, _port: ["127.0.0.1"] if host == "localhost" else [],
                timeout=2.0,
            )
        )
        assert report["overall_status"] == "ok"
        assert report["loopback"]["status"] == "ok"
        assert report["loopback"]["direct_reachable"] is True
        assert report["loopback"]["would_use_proxy"] is False
        assert report["loopback"]["bypassed_by_no_proxy"] is True
        assert report["proxy_env"]["no_proxy_covers_loopback"] is True


def test_port_specific_no_proxy_matches_exact_loopback_port_only(live_health_server):
    health_url, live_port = live_health_server
    dead_proxy_port = _free_closed_loopback_port()
    other_port = live_port + 1 if live_port < 65535 else live_port - 1

    # Port-scoped NO_PROXY targeting a different port must NOT falsely report loopback coverage.
    mismatched = asyncio.run(
        diagnose_network_connectivity(
            loopback_url=health_url,
            env={
                "HTTP_PROXY": f"http://127.0.0.1:{dead_proxy_port}",
                "NO_PROXY": f"127.0.0.1:{other_port}",
            },
            system_proxies={},
            net_if_addrs_fn=lambda: {},
            resolver=lambda host, _port: ["127.0.0.1"] if host == "localhost" else [],
            timeout=2.0,
        )
    )
    assert mismatched["proxy_env"]["no_proxy_covers_loopback"] is False
    assert mismatched["loopback"]["would_use_proxy"] is True
    assert mismatched["loopback"]["bypassed_by_no_proxy"] is False
    assert mismatched["loopback"]["status"] == "proxy_intercepted_unreachable"
    assert mismatched["overall_status"] == "error"

    # Port-scoped NO_PROXY targeting the exact live loopback port bypasses cleanly.
    matched = asyncio.run(
        diagnose_network_connectivity(
            loopback_url=health_url,
            env={
                "HTTP_PROXY": f"http://127.0.0.1:{dead_proxy_port}",
                "NO_PROXY": f"127.0.0.1:{live_port}",
            },
            system_proxies={},
            net_if_addrs_fn=lambda: {},
            resolver=lambda host, _port: ["127.0.0.1"] if host == "localhost" else [],
            timeout=2.0,
        )
    )
    assert matched["proxy_env"]["no_proxy_covers_loopback"] is True
    assert matched["loopback"]["would_use_proxy"] is False
    assert matched["loopback"]["bypassed_by_no_proxy"] is True
    assert matched["loopback"]["status"] == "ok"
    assert matched["overall_status"] == "ok"


def test_tun_fake_ip_and_localhost_dns_hijack_detection():
    seen_requests = []

    def ok_transport(request: httpx.Request) -> httpx.Response:
        seen_requests.append((request.method, str(request.url), dict(request.headers)))
        return httpx.Response(200)

    # 1. Target domain resolves to Clash/Mihomo Fake-IP 198.18.0.42 + TUN adapter name.
    report = asyncio.run(
        diagnose_network_connectivity(
            loopback_url="http://127.0.0.1:10392/api/health",
            target_url="https://api.deepseek.com/v1",
            env={},
            system_proxies={},
            resolver=lambda host, _port: ["127.0.0.1"] if host == "localhost" else ["198.18.0.42"],
            net_if_addrs_fn=lambda: {"Meta": [SimpleNamespace(address="198.18.0.1")]},
            direct_transport=httpx.MockTransport(ok_transport),
        )
    )
    assert report["tun"]["tun_detected"] is True
    assert report["tun"]["fake_ip_detected"] is True
    assert report["tun"]["localhost_hijacked"] is False
    assert "Meta" in report["tun"]["interfaces"]
    assert report["target"]["dns_class"] == "fake_ip_198_18"
    assert report["target"]["status"] == "tun_warning"
    assert report["overall_status"] == "warning"
    # Strictly read-only HEAD on target with zero auth headers.
    target_reqs = [item for item in seen_requests if "deepseek.com" in item[1]]
    assert len(target_reqs) == 1
    assert target_reqs[0][0] == "HEAD"
    assert "authorization" not in {k.lower() for k in target_reqs[0][2]}
    assert "x-api-key" not in {k.lower() for k in target_reqs[0][2]}

    # 2. Localhost DNS hijacked to non-loopback Fake-IP.
    hijacked = asyncio.run(
        diagnose_network_connectivity(
            loopback_url="http://127.0.0.1:10392/api/health",
            env={},
            system_proxies={},
            resolver=lambda _host, _port: ["198.18.0.10"],
            net_if_addrs_fn=lambda: {},
            direct_transport=httpx.MockTransport(ok_transport),
        )
    )
    assert hijacked["tun"]["localhost_hijacked"] is True
    assert hijacked["loopback"]["status"] == "tun_dns_hijacked"
    assert hijacked["overall_status"] == "error"


def test_target_endpoint_compares_direct_vs_proxy_without_sending_api_key_or_inference():
    seen_headers = []

    def fail_direct(request: httpx.Request) -> httpx.Response:
        seen_headers.append(("direct", request.method, str(request.url), dict(request.headers)))
        if request.url.host == "127.0.0.1":
            return httpx.Response(200)
        raise httpx.ConnectTimeout("timed out")

    def ok_proxy(request: httpx.Request) -> httpx.Response:
        seen_headers.append(("proxy", request.method, str(request.url), dict(request.headers)))
        return httpx.Response(401)  # 401 without API key proves TLS + HTTP reachability!

    report = asyncio.run(
        diagnose_network_connectivity(
            loopback_url="http://127.0.0.1:10392/api/health",
            target_url="https://api.openai.com/v1",
            profile={"id": "p1", "name": "OpenAI", "provider": "openai", "base_url": "https://api.openai.com/v1"},
            env={"HTTPS_PROXY": "http://u:secret_pw@127.0.0.1:7890", "NO_PROXY": "127.0.0.1,localhost"},
            system_proxies={},
            resolver=lambda host, _port: ["127.0.0.1"] if host == "localhost" else ["104.18.7.192"],
            net_if_addrs_fn=lambda: {},
            direct_transport=httpx.MockTransport(fail_direct),
            proxy_transport=httpx.MockTransport(ok_proxy),
        )
    )
    assert report["target"]["status"] == "proxy_required"
    assert report["target"]["direct_probe"]["reachable"] is False
    assert report["target"]["proxy_probe"]["reachable"] is True
    assert report["target"]["proxy_probe"]["http_status"] == 401
    assert report["overall_status"] == "error"
    assert "secret_pw" not in json.dumps(report, ensure_ascii=False)
    for _mode, method, url, headers in seen_headers:
        if "openai.com" in url:
            assert method == "HEAD"
            assert "/chat/completions" not in url
            assert "authorization" not in {k.lower() for k in headers}


def test_router_network_diagnostics_respects_redaction_zero_inference_validation_and_423_lock(
    tmp_path, monkeypatch, live_health_server
):
    from wechat_decrypt_tool import api as api_module
    from wechat_decrypt_tool.credential_vault import get_credential_vault
    from wechat_decrypt_tool.routers import ai as ai_router

    _health_url, live_port = live_health_server
    store = AIStore(tmp_path / "ai")
    secret_key = "sk-router-ultra-secret-987654"
    store.put(
        "profile",
        dict(
            name="Local Ollama",
            provider="ollama",
            protocol="openai",
            base_url="http://127.0.0.1:11434/v1",
            api_key=secret_key,
            revision=1,
            model="qwen2.5",
            saved_models=[],
            vision=False,
            context_window=32768,
        ),
        id="prof_1",
    )
    models = ModelService(store)

    async def forbid_invoke(*args, **kwargs):
        raise AssertionError("network diagnostics must never call ModelService.invoke")

    async def forbid_catalog(*args, **kwargs):
        raise AssertionError("network diagnostics must never call ModelService.catalog")

    models.invoke = forbid_invoke
    models.catalog = forbid_catalog
    fake_service = SimpleNamespace(store=store, models=models)
    monkeypatch.setattr(ai_router, "get_ai_service", lambda: fake_service)

    dead_port = _free_closed_loopback_port()
    monkeypatch.setenv("HTTP_PROXY", f"http://myuser:MyProxySecret77@127.0.0.1:{dead_port}")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)
    monkeypatch.delenv("ALL_PROXY", raising=False)
    monkeypatch.delenv("all_proxy", raising=False)

    vault = get_credential_vault()
    monkeypatch.setattr(vault, "authorize_request", lambda: (1, None))
    monkeypatch.setattr(vault, "request_epoch_is_current", lambda _epoch: True)
    monkeypatch.setattr(api_module.app.state, "desktop_app_lock_approved", True, raising=False)

    # 0. Non-local host is rejected with 403 by local_only boundary.
    remote_client = TestClient(api_module.app, base_url="http://example.com", client=("198.51.100.10", 50000))
    assert remote_client.post("/api/ai/diagnostics/network", json={}).status_code == 403

    client = TestClient(api_module.app, base_url=f"http://127.0.0.1:{live_port}", client=("127.0.0.1", 50000))

    # 1. Valid profile diagnostic returns proxy interception diagnosis with zero leaks & zero usage records.
    res = client.post("/api/ai/diagnostics/network", json={"profile_id": "prof_1"})
    assert res.status_code == 200
    body = res.json()
    assert body["read_only"] is True
    assert body["model_inference_called"] is False
    assert body["loopback"]["direct_reachable"] is True
    assert body["loopback"]["status"] == "proxy_intercepted_unreachable"
    assert body["loopback"]["intercepting_proxy"] == f"http://***@127.0.0.1:{dead_port}"
    assert body["target"]["url"] == "http://127.0.0.1:11434/v1"
    raw_text = json.dumps(body, ensure_ascii=False)
    assert secret_key not in raw_text
    assert "myuser" not in raw_text
    assert "MyProxySecret77" not in raw_text
    assert store.list("usage") == []

    # 2. Invalid base_url (contains credentials or non-HTTPS remote) is rejected with 422.
    bad_cred = client.post("/api/ai/diagnostics/network", json={"base_url": "https://u:p@api.openai.com/v1"})
    assert bad_cred.status_code == 422
    assert "u:p" not in bad_cred.text

    bad_http = client.post("/api/ai/diagnostics/network", json={"base_url": "http://api.openai.com/v1"})
    assert bad_http.status_code == 422

    # 3. Unknown profile returns 404.
    missing = client.post("/api/ai/diagnostics/network", json={"profile_id": "does_not_exist"})
    assert missing.status_code == 404

    # 4. Locked app returns HTTP 423.
    monkeypatch.setattr(vault, "authorize_request", lambda: (None, "APP_LOCK_LOCKED"))
    locked = client.post("/api/ai/diagnostics/network", json={})
    assert locked.status_code == 423
