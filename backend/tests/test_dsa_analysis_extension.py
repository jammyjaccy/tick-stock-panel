"""DSA 只读分析入口 (backend/app/custom/dsa_analysis) 的契约与安全测试.

覆盖:
- 白名单: 分析类 GET/POST 放行; 写操作 (配置 PUT、删除 DELETE、告警增删改) 拒绝
- 路径绕过: 点段、百分号编码、反斜杠、非 /api 前缀、任意目标 URL
- DSA_BASE_URL 解析: 默认值、尾斜杠、非法 scheme/凭据/查询串
- 代理响应 envelope: source 标注 base_url + fetched_at + upstream_status
- 上游错误: 4xx 透传错误、5xx 映射 502、401/403 映射 502 (不误触发 TSP 登录跳转)
- DSA 不可达: 503 与清晰文案; status 探活永远 200
- 查询参数转发: 去掉代理自身 path, 其余保留
- 读超时分级: analyze 60s / profile 45s / 其余 20s
- 请求体限制: 非 JSON 415、超大 413
- 扩展发现: configure_backend_extensions 注册 /api/dsa 路由
"""
from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.custom.dsa_analysis import EXTENSION_ID, routes
from app.custom.dsa_analysis import client as dsa_client
from app.custom.dsa_analysis.client import (
    ANALYZE_READ_TIMEOUT_S,
    DEFAULT_BASE_URL,
    DEFAULT_READ_TIMEOUT_S,
    PROFILE_READ_TIMEOUT_S,
    DsaConfigError,
    DsaPathRejectedError,
    DsaUpstreamError,
    UpstreamResponse,
    check_path,
    resolve_base_url,
    sanitize_query,
)
from app.extensions.loader import configure_backend_extensions

BASE = "http://127.0.0.1:8123"


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(routes.router)
    return app


@pytest.fixture()
def client(monkeypatch) -> TestClient:
    monkeypatch.setenv("DSA_BASE_URL", BASE)
    return TestClient(_app())


class _Recorder:
    """记录代理调用参数, 按需返回固定上游响应."""

    def __init__(self, response: UpstreamResponse | None = None, error: Exception | None = None):
        self.calls: list[dict] = []
        self.response = response
        self.error = error

    async def __call__(self, base_url, method, path, *, query=None, json_body=None, timeout_s=0):
        self.calls.append(
            {
                "base_url": base_url,
                "method": method,
                "path": path,
                "query": query,
                "json_body": json_body,
                "timeout_s": timeout_s,
            }
        )
        if self.error is not None:
            raise self.error
        assert self.response is not None
        return self.response


def _json_response(payload: str, status_code: int = 200) -> UpstreamResponse:
    return UpstreamResponse(
        status_code=status_code,
        content=payload.encode("utf-8"),
        content_type="application/json",
    )


# ---- 白名单: 放行面 ------------------------------------------------------


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/health"),
        ("GET", "/api/v1/history"),
        ("GET", "/api/v1/history/stocks"),
        ("GET", "/api/v1/history/12"),
        ("GET", "/api/v1/history/ab12cd/news"),
        ("GET", "/api/v1/analysis/tasks"),
        ("GET", "/api/v1/analysis/status/6d8716b8588a4de2a6b907a7b1e3a2b3"),
        ("GET", "/api/v1/stocks/600519/profile"),
        ("GET", "/api/v1/stocks/600519.SH/quote"),
        ("GET", "/api/v1/agent/status"),
        ("GET", "/api/v1/alerts/rules"),
        ("GET", "/api/v1/alerts/triggers"),
        ("GET", "/api/v1/intelligence/items"),
        ("POST", "/api/v1/analysis/analyze"),
    ],
)
def test_allowlist_accepts_readonly_analysis_paths(method, path):
    assert check_path(method, path) == path


@pytest.mark.parametrize(
    "method,path",
    [
        # 配置与删除: 写操作
        ("PUT", "/api/v1/system/config"),
        ("POST", "/api/v1/system/config"),
        ("DELETE", "/api/v1/history"),
        ("DELETE", "/api/v1/history/by-code/600519"),
        ("PATCH", "/api/v1/alerts/rules/1"),
        ("POST", "/api/v1/alerts/rules"),
        ("DELETE", "/api/v1/alerts/rules/1"),
        ("POST", "/api/v1/alerts/rules/1/enable"),
        # 其他写风格端点
        ("POST", "/api/v1/agent/chat"),
        ("POST", "/api/v1/intelligence/sources"),
        ("POST", "/api/v1/intelligence/sources/fetch-enabled"),
        ("POST", "/api/v1/stocks/watchlist/add"),
        # 路径绕过
        ("GET", "/api/v1/history/../system/config"),
        ("GET", "/api/v1/history/%2e%2e/%2e%2e/system/config"),
        ("GET", "/api/v1/history\\..\\system\\config"),
        ("GET", "//api/v1/history"),
        ("GET", "/api/v1/history/"),
        ("GET", "/api//v1/history"),
        ("GET", "http://evil.example/api/v1/history"),
        ("GET", "api/v1/history"),
        ("GET", "/api"),
        ("GET", ""),
    ],
)
def test_allowlist_rejects_writes_and_bypasses(method, path):
    with pytest.raises(DsaPathRejectedError):
        check_path(method, path)


def test_allowlist_rejects_unknown_suffix_on_stock_paths():
    with pytest.raises(DsaPathRejectedError):
        check_path("GET", "/api/v1/stocks/600519/../../system/config")
    with pytest.raises(DsaPathRejectedError):
        check_path("GET", "/api/v1/stocks/600519/unknown")


# ---- DSA_BASE_URL 解析 ---------------------------------------------------


def test_base_url_defaults_when_env_missing(monkeypatch):
    monkeypatch.delenv("DSA_BASE_URL", raising=False)
    assert resolve_base_url() == DEFAULT_BASE_URL


def test_base_url_strips_trailing_slash(monkeypatch):
    monkeypatch.setenv("DSA_BASE_URL", "http://127.0.0.1:9000/")
    assert resolve_base_url() == "http://127.0.0.1:9000"


@pytest.mark.parametrize(
    "value",
    [
        "ftp://127.0.0.1:8001",
        "127.0.0.1:8001",
        "http://user:pass@127.0.0.1:8001",
        "http://127.0.0.1:8001/?a=1",
        "http://127.0.0.1:8001/#x",
        "http://",
    ],
)
def test_base_url_rejects_invalid_values(monkeypatch, value):
    monkeypatch.setenv("DSA_BASE_URL", value)
    with pytest.raises(DsaConfigError):
        resolve_base_url()


# ---- 查询参数 ------------------------------------------------------------


def test_sanitize_query_drops_proxy_path_and_keeps_rest():
    items = [("path", "/api/v1/history"), ("stock_code", "600519"), ("limit", "5")]
    assert sanitize_query(items) == [("stock_code", "600519"), ("limit", "5")]


def test_sanitize_query_rejects_oversized_query():
    with pytest.raises(DsaPathRejectedError):
        sanitize_query([("q", "x" * 3000)])


# ---- 代理路由 ------------------------------------------------------------


def test_proxy_success_wraps_source_metadata(client, monkeypatch):
    recorder = _Recorder(
        _json_response('{"total":0,"items":[],"page":1,"limit":5}')
    )
    monkeypatch.setattr(routes, "fetch_upstream", recorder)

    resp = client.get(
        "/api/dsa/proxy",
        params={"path": "/api/v1/history", "stock_code": "600519", "limit": 5},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["data"] == {"total": 0, "items": [], "page": 1, "limit": 5}
    assert body["error"] is None
    source = body["source"]
    assert source["service"] == "daily_stock_analysis"
    assert source["base_url"] == BASE
    assert source["path"] == "/api/v1/history"
    assert source["upstream_status"] == 200
    assert source["fetched_at"].endswith("+08:00")
    assert recorder.calls[0]["query"] == [("stock_code", "600519"), ("limit", "5")]
    assert recorder.calls[0]["base_url"] == BASE


def test_proxy_post_analysis_forwards_json_body(client, monkeypatch):
    recorder = _Recorder(
        _json_response('{"task_id":"t1","status":"pending"}', status_code=202)
    )
    monkeypatch.setattr(routes, "fetch_upstream", recorder)

    resp = client.post(
        "/api/dsa/proxy",
        params={"path": "/api/v1/analysis/analyze"},
        json={"stock_code": "600519", "async_mode": True, "notify": False},
    )

    assert resp.status_code == 202
    assert recorder.calls[0]["method"] == "POST"
    assert recorder.calls[0]["json_body"] == {
        "stock_code": "600519",
        "async_mode": True,
        "notify": False,
    }
    assert recorder.calls[0]["timeout_s"] == 60.0


@pytest.mark.parametrize(
    "target,expected",
    [
        ("/api/v1/analysis/analyze", ANALYZE_READ_TIMEOUT_S),
        ("/api/v1/stocks/600519/profile", PROFILE_READ_TIMEOUT_S),
        ("/api/v1/stocks/00700/profile", PROFILE_READ_TIMEOUT_S),
        ("/api/v1/stocks/600519/quote", DEFAULT_READ_TIMEOUT_S),
        ("/api/v1/history", DEFAULT_READ_TIMEOUT_S),
        ("/api/v1/analysis/status/abc", DEFAULT_READ_TIMEOUT_S),
    ],
)
def test_read_timeout_for_picks_timeout_per_endpoint(target, expected):
    assert routes._read_timeout_for(target) == expected


def test_read_timeout_analyze_wins_over_profile_suffix():
    """三级判定保持 analyze 优先, 不因路径里出现 profile 字样而降级到 45s."""
    assert (
        routes._read_timeout_for("/api/v1/stocks/600519/profile/analysis/analyze")
        == ANALYZE_READ_TIMEOUT_S
    )


def test_proxy_uses_profile_timeout_for_profile_path(client, monkeypatch):
    """profile 聚合多块数据实测 8-18s, 代理需要 45s 而不是默认 20s."""
    recorder = _Recorder(_json_response('{"requested_code":"600519"}'))
    monkeypatch.setattr(routes, "fetch_upstream", recorder)

    resp = client.get(
        "/api/dsa/proxy", params={"path": "/api/v1/stocks/600519/profile"}
    )

    assert resp.status_code == 200
    assert recorder.calls[0]["timeout_s"] == 45.0


def test_proxy_keeps_default_timeout_for_other_reads(client, monkeypatch):
    """只有 profile 放宽, 其余只读接口仍保持 20s, 避免整体变慢."""
    recorder = _Recorder(_json_response("[]"))
    monkeypatch.setattr(routes, "fetch_upstream", recorder)

    resp = client.get(
        "/api/dsa/proxy", params={"path": "/api/v1/stocks/600519/quote"}
    )

    assert resp.status_code == 200
    assert recorder.calls[0]["timeout_s"] == 20.0


def test_proxy_rejects_write_path_without_calling_dsa(client, monkeypatch):
    recorder = _Recorder(_json_response("{}"))
    monkeypatch.setattr(routes, "fetch_upstream", recorder)

    resp = client.post(
        "/api/dsa/proxy",
        params={"path": "/api/v1/alerts/rules"},
        json={"name": "x"},
    )

    assert resp.status_code == 403
    assert "白名单" in resp.json()["detail"]
    assert recorder.calls == []


def test_proxy_rejects_delete_method(client):
    resp = client.request(
        "DELETE", "/api/dsa/proxy", params={"path": "/api/v1/history"}
    )
    assert resp.status_code == 405


def test_proxy_maps_dsa_auth_rejection_to_502(client, monkeypatch):
    recorder = _Recorder(_json_response('{"error":"unauthorized","message":"login"}', status_code=401))
    monkeypatch.setattr(routes, "fetch_upstream", recorder)

    resp = client.get("/api/dsa/proxy", params={"path": "/api/v1/history"})

    assert resp.status_code == 502
    body = resp.json()
    assert body["source"]["upstream_status"] == 401
    assert "DSA 拒绝了代理请求" in body["error"]["detail"]


def test_proxy_passes_through_dsa_4xx_error_detail(client, monkeypatch):
    recorder = _Recorder(
        _json_response('{"error":"duplicate","message":"股票正在分析中"}', status_code=409)
    )
    monkeypatch.setattr(routes, "fetch_upstream", recorder)

    resp = client.post(
        "/api/dsa/proxy",
        params={"path": "/api/v1/analysis/analyze"},
        json={"stock_code": "600519"},
    )

    assert resp.status_code == 409
    body = resp.json()
    assert body["error"] == {"status": 409, "detail": "股票正在分析中"}
    assert body["source"]["upstream_status"] == 409


def test_proxy_maps_dsa_5xx_to_502(client, monkeypatch):
    recorder = _Recorder(
        _json_response(
            '{"error":"backend_not_configured","message":"analysis backend not configured"}',
            status_code=500,
        )
    )
    monkeypatch.setattr(routes, "fetch_upstream", recorder)

    resp = client.post(
        "/api/dsa/proxy",
        params={"path": "/api/v1/analysis/analyze"},
        json={"stock_code": "600519"},
    )

    assert resp.status_code == 502
    assert resp.json()["error"]["status"] == 500
    assert "analysis backend not configured" in resp.json()["error"]["detail"]


def test_proxy_reports_unreachable_dsa_as_503(client, monkeypatch):
    recorder = _Recorder(error=DsaUpstreamError("无法连接 DSA", status_code=503))
    monkeypatch.setattr(routes, "fetch_upstream", recorder)

    resp = client.get("/api/dsa/proxy", params={"path": "/api/v1/history"})

    assert resp.status_code == 503
    assert "无法连接 DSA" in resp.json()["detail"]


def test_proxy_rejects_oversized_body(client):
    resp = client.post(
        "/api/dsa/proxy",
        params={"path": "/api/v1/analysis/analyze"},
        content=b"x" * 64_001,
        headers={"content-type": "application/json"},
    )
    assert resp.status_code == 413


def test_proxy_rejects_non_json_body(client):
    resp = client.post(
        "/api/dsa/proxy",
        params={"path": "/api/v1/analysis/analyze"},
        content=b"stock_code=600519",
        headers={"content-type": "text/plain"},
    )
    assert resp.status_code == 415


# ---- 状态探活 ------------------------------------------------------------


def test_status_reports_unreachable_without_raising(client, monkeypatch):
    recorder = _Recorder(error=DsaUpstreamError("无法连接 DSA", status_code=503))
    monkeypatch.setattr(routes, "fetch_upstream", recorder)

    resp = client.get("/api/dsa/status")

    assert resp.status_code == 200
    body = resp.json()
    assert body["configured"] is True
    assert body["reachable"] is False
    assert body["base_url"] == BASE
    assert "无法连接 DSA" in body["detail"]


def test_status_reports_invalid_base_url(monkeypatch):
    monkeypatch.setenv("DSA_BASE_URL", "ftp://bad")
    client = TestClient(_app())

    resp = client.get("/api/dsa/status")

    assert resp.status_code == 200
    body = resp.json()
    assert body["configured"] is False
    assert body["reachable"] is False
    assert "DSA_BASE_URL" in body["detail"]


def test_status_reports_health_and_auth_requirement(client, monkeypatch):
    async def fake(base_url, method, path, *, query=None, json_body=None, timeout_s=0):
        if path == "/api/health":
            return _json_response('{"status":"ok"}')
        if path == "/api/v1/auth/status":
            return _json_response('{"authEnabled": true, "loggedIn": false}')
        raise AssertionError(path)

    monkeypatch.setattr(routes, "fetch_upstream", fake)

    resp = client.get("/api/dsa/status")

    body = resp.json()
    assert body["reachable"] is True
    assert body["health_status"] == "ok"
    assert body["auth_required"] is True
    assert "管理员认证" in body["detail"]


# ---- 扩展发现 ------------------------------------------------------------


def test_extension_registers_dsa_routes():
    app = FastAPI()
    registry, errors = configure_backend_extensions(app)

    assert not any("dsa_analysis" in error.module for error in errors)
    assert EXTENSION_ID in registry.extension_ids()
    paths = {getattr(route, "path", "") for route in app.routes}
    assert "/api/dsa/status" in paths
    assert "/api/dsa/proxy" in paths


def test_fetch_upstream_uses_trust_env_false_and_no_redirects(monkeypatch):
    """真实 httpx 客户端不得读取系统代理, 也不跟随重定向 (SSRF 防护)."""
    captured: dict = {}

    class _FakeClient:
        def __init__(self, **kwargs):
            captured["kwargs"] = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def request(self, method, url, **kwargs):
            captured["request"] = {"method": method, "url": url, **kwargs}
            return type(
                "Resp",
                (),
                {
                    "status_code": 200,
                    "content": b"{}",
                    "headers": {"content-type": "application/json"},
                },
            )()

    monkeypatch.setattr(dsa_client.httpx, "AsyncClient", _FakeClient)

    response = asyncio.run(
        dsa_client.fetch_upstream(BASE, "GET", "/api/health", query=[("a", "b")])
    )

    assert response.status_code == 200
    assert captured["kwargs"]["trust_env"] is False
    assert captured["kwargs"]["follow_redirects"] is False
    assert captured["request"]["url"] == f"{BASE}/api/health"
    assert captured["request"]["params"] == [("a", "b")]
