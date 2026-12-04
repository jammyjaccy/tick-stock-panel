"""DSA 只读代理路由: GET /api/dsa/status 与 GET|POST /api/dsa/proxy.

归属: 本扩展的 HTTP 薄层, 只做参数校验、白名单检查与响应封装.
数据真实来源始终是 DSA, 响应 envelope 中的 source 字段即来源标注.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.market_time import CN_TZ

from .client import (
    ANALYZE_READ_TIMEOUT_S,
    DEFAULT_BASE_URL,
    DEFAULT_READ_TIMEOUT_S,
    DSA_BASE_URL_ENV,
    PROFILE_READ_TIMEOUT_S,
    DsaConfigError,
    DsaPathRejectedError,
    DsaUpstreamError,
    UpstreamResponse,
    check_path,
    fetch_upstream,
    resolve_base_url,
    sanitize_query,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/dsa", tags=["dsa"])

SERVICE_NAME = "daily_stock_analysis"
_MAX_BODY_BYTES = 64_000
_DETAIL_MAX_CHARS = 500


def _read_timeout_for(target: str) -> float:
    """按目标端点选读超时: analyze 最久, profile 聚合多块数据次之, 其余用默认值."""
    if target.endswith("/analysis/analyze"):
        return ANALYZE_READ_TIMEOUT_S
    if target.endswith("/profile"):
        return PROFILE_READ_TIMEOUT_S
    return DEFAULT_READ_TIMEOUT_S


def _now_iso() -> str:
    return datetime.now(CN_TZ).isoformat(timespec="seconds")


def _source(base_url: str, path: str, upstream_status: int, fetched_at: str) -> dict:
    return {
        "service": SERVICE_NAME,
        "base_url": base_url,
        "path": path,
        "upstream_status": upstream_status,
        "fetched_at": fetched_at,
    }


def _parse_json(content: bytes) -> object | None:
    if not content:
        return None
    try:
        return json.loads(content)
    except (ValueError, UnicodeDecodeError):
        return None


def _error_detail(payload: object) -> str:
    """从 DSA ErrorResponse ({error, message, detail}) 中提取用户可读文案."""
    if isinstance(payload, dict):
        for key in ("message", "detail", "error"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:_DETAIL_MAX_CHARS]
            if isinstance(value, dict):
                nested = value.get("message") or value.get("detail")
                if isinstance(nested, str) and nested.strip():
                    return nested.strip()[:_DETAIL_MAX_CHARS]
    if isinstance(payload, str) and payload.strip():
        return payload.strip()[:_DETAIL_MAX_CHARS]
    return ""


def _decode(upstream: UpstreamResponse) -> tuple[object | None, str]:
    """解析上游响应, 返回 (payload, 解析错误说明)."""
    if upstream.is_json():
        payload = _parse_json(upstream.content)
        if payload is None and upstream.content.strip():
            return None, "DSA 返回了无法解析的 JSON"
        return payload, ""
    text = upstream.content.decode("utf-8", errors="replace").strip()
    return (text[:_DETAIL_MAX_CHARS] if text else None), ""


@router.get("/status")
async def dsa_status() -> dict:
    """DSA 探活与配置状态. 永远返回 200, 由前端渲染清晰提示而不是白屏."""
    checked_at = _now_iso()
    raw_env = (os.environ.get(DSA_BASE_URL_ENV) or "").strip()
    try:
        base_url = resolve_base_url()
    except DsaConfigError as exc:
        return {
            "configured": False,
            "base_url": raw_env or DEFAULT_BASE_URL,
            "reachable": False,
            "auth_required": None,
            "health_status": None,
            "detail": str(exc),
            "checked_at": checked_at,
        }

    try:
        health = await fetch_upstream(base_url, "GET", "/api/health", timeout_s=5.0)
    except DsaUpstreamError as exc:
        logger.info("DSA health probe failed: %s", exc)
        return {
            "configured": True,
            "base_url": base_url,
            "reachable": False,
            "auth_required": None,
            "health_status": None,
            "detail": str(exc),
            "checked_at": checked_at,
        }

    reachable = health.status_code == 200
    detail = "" if reachable else f"DSA 健康检查返回 HTTP {health.status_code}"
    health_payload = _parse_json(health.content)

    auth_required = None
    try:
        auth = await fetch_upstream(
            base_url, "GET", "/api/v1/auth/status", timeout_s=5.0
        )
        if auth.status_code == 200:
            auth_payload = _parse_json(auth.content)
            if isinstance(auth_payload, dict):
                auth_required = bool(auth_payload.get("authEnabled"))
    except DsaUpstreamError:
        auth_required = None

    if reachable and auth_required:
        detail = (
            "DSA 已开启管理员认证, 只读代理不带 DSA 会话, "
            "分析类接口会被 DSA 拒绝; 请先在 DSA 侧关闭认证或为代理提供会话"
        )

    return {
        "configured": True,
        "base_url": base_url,
        "reachable": reachable,
        "auth_required": auth_required,
        "health_status": health_payload.get("status") if isinstance(health_payload, dict) else None,
        "detail": detail,
        "checked_at": checked_at,
    }


@router.get("/proxy")
async def dsa_proxy_get(request: Request, path: str) -> JSONResponse:
    return await _proxy(request, path)


@router.post("/proxy")
async def dsa_proxy_post(request: Request, path: str) -> JSONResponse:
    return await _proxy(request, path)


async def _proxy(request: Request, path: str) -> JSONResponse:
    try:
        base_url = resolve_base_url()
    except DsaConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    try:
        target = check_path(request.method, path)
    except DsaPathRejectedError as exc:
        logger.warning("DSA proxy rejected %s %s", exc.method, exc.path)
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    try:
        query = sanitize_query(request.query_params.multi_items())
    except DsaPathRejectedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    body: object | None = None
    if request.method == "POST":
        raw = await request.body()
        if len(raw) > _MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="请求体超过 64KB 上限")
        if raw:
            content_type = (request.headers.get("content-type") or "").lower()
            if "application/json" not in content_type:
                raise HTTPException(status_code=415, detail="代理只接受 JSON 请求体")
            try:
                body = json.loads(raw)
            except (ValueError, UnicodeDecodeError) as exc:
                raise HTTPException(status_code=400, detail="请求体不是合法 JSON") from exc
            if not isinstance(body, (dict, list)):
                raise HTTPException(status_code=400, detail="JSON 请求体必须是对象或数组")

    timeout_s = _read_timeout_for(target)
    try:
        upstream = await fetch_upstream(
            base_url,
            request.method,
            target,
            query=query,
            json_body=body,
            timeout_s=timeout_s,
        )
    except DsaUpstreamError as exc:
        logger.info("DSA proxy upstream error: %s", exc)
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    fetched_at = _now_iso()
    source = _source(base_url, target, upstream.status_code, fetched_at)

    # DSA 自己的 401/403 说明代理没有 DSA 会话; 不能原样透传 401,
    # 否则前端会误判为 TSP 会话过期并跳登录页.
    if upstream.status_code in (401, 403):
        return JSONResponse(
            status_code=502,
            content={
                "source": source,
                "data": None,
                "error": {
                    "status": upstream.status_code,
                    "detail": (
                        "DSA 拒绝了代理请求 (HTTP "
                        f"{upstream.status_code}). 若 DSA 开启了管理员认证, "
                        "只读代理没有 DSA 会话. 请在 DSA 侧关闭认证或改用无认证实例"
                    ),
                },
            },
        )

    payload, decode_error = _decode(upstream)
    if 200 <= upstream.status_code < 300:
        return JSONResponse(
            status_code=upstream.status_code,
            content={"source": source, "data": payload, "error": None},
        )

    detail = _error_detail(payload) or decode_error or f"DSA 返回 HTTP {upstream.status_code}"
    proxy_status = upstream.status_code if upstream.status_code < 500 else 502
    return JSONResponse(
        status_code=proxy_status,
        content={
            "source": source,
            "data": payload,
            "error": {"status": upstream.status_code, "detail": detail},
        },
    )
