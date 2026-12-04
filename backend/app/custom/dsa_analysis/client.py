"""DSA 只读代理的路径白名单与上游调用.

安全边界:
  - 目标地址只来自环境变量 DSA_BASE_URL (默认 http://127.0.0.1:8001),
    不接收调用方传入的 URL, 因此不存在任意目标转发.
  - 只放行 (方法, 路径) 白名单; 写操作 (配置 PUT、删除 DELETE、告警增删改)
    一律拒绝. POST 只开放分析触发类端点.
  - 路径拒绝百分号编码、反斜杠、查询串和点段, 避免解码差异绕过白名单.
  - 不转发 TSP 的 Cookie / Authorization, 不跟随重定向.
  - trust_env=False: 本机回环请求不经过 HTTP(S)_PROXY, 避免把内网请求发到代理.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

DSA_BASE_URL_ENV = "DSA_BASE_URL"
DEFAULT_BASE_URL = "http://127.0.0.1:8001"

DEFAULT_CONNECT_TIMEOUT_S = 3.0
DEFAULT_READ_TIMEOUT_S = 20.0
# profile 要聚合行情 + 日线 + 历史报告 + 资讯 + 持仓, 实测 A 股 17-18s,
# 港股 8.5-11.5s 且偶发首次超 20s, 20s 会直接 504, 因此单列一档.
PROFILE_READ_TIMEOUT_S = 45.0
ANALYZE_READ_TIMEOUT_S = 60.0

_CODE = r"[A-Za-z0-9._-]{1,32}"
_TOKEN = r"[A-Za-z0-9_-]{1,64}"

# (方法, 完整路径正则). 顺序无关, 使用 fullmatch 精确匹配.
_ALLOWED_ROUTES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (method, re.compile(pattern))
    for method, pattern in (
        # 探活与 DSA 自身认证状态 (只读)
        ("GET", r"/api/health"),
        ("GET", r"/api/v1/auth/status"),
        # 分析任务: 列表 / 状态 / 运行流 (只读)
        ("GET", r"/api/v1/analysis/tasks"),
        ("GET", rf"/api/v1/analysis/tasks/{_TOKEN}/flow"),
        ("GET", rf"/api/v1/analysis/status/{_TOKEN}"),
        # 历史分析报告与关联资讯 (只读)
        ("GET", r"/api/v1/history"),
        ("GET", r"/api/v1/history/stocks"),
        ("GET", rf"/api/v1/history/{_TOKEN}"),
        ("GET", rf"/api/v1/history/{_TOKEN}/(news|markdown|diagnostics|flow)"),
        # 个股聚合档案 / 行情 / 日线 (只读)
        ("GET", r"/api/v1/stocks/watchlist"),
        ("GET", rf"/api/v1/stocks/{_CODE}/(profile|quote|history)"),
        # DSA Agent 能力状态 (只读; 不开放对话与会话写入)
        ("GET", r"/api/v1/agent/(status|models|skills)"),
        # DSA 告警只读清单 (增删改一律拒绝)
        ("GET", r"/api/v1/alerts/rules"),
        ("GET", r"/api/v1/alerts/rules/[0-9]{1,20}"),
        ("GET", r"/api/v1/alerts/triggers"),
        ("GET", r"/api/v1/alerts/notifications"),
        # DSA 资讯情报只读 (来源创建/抓取属于写操作, 不开放)
        ("GET", r"/api/v1/intelligence/items"),
        ("GET", r"/api/v1/intelligence/sources"),
        ("GET", r"/api/v1/intelligence/sources/templates"),
        # DSA 数据能力概览 (只读)
        ("GET", r"/api/v1/data/(overview|capabilities)"),
        # 分析触发: 只此一个写风格端点, 且只产生分析任务, 不改 DSA 配置.
        ("POST", r"/api/v1/analysis/analyze"),
    )
)

_PATH_MAX_CHARS = 256
_QUERY_MAX_CHARS = 2_048
_QUERY_MAX_ITEMS = 24


class DsaConfigError(RuntimeError):
    """DSA_BASE_URL 缺失或格式非法."""


class DsaPathRejectedError(RuntimeError):
    """方法或路径不在只读白名单内."""

    def __init__(self, message: str, *, method: str, path: str) -> None:
        super().__init__(message)
        self.method = method
        self.path = path


class DsaUpstreamError(RuntimeError):
    """DSA 不可达或响应异常."""

    def __init__(self, message: str, *, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class UpstreamResponse:
    status_code: int
    content: bytes
    content_type: str

    def is_json(self) -> bool:
        return "json" in self.content_type.lower()


def resolve_base_url() -> str:
    raw = (os.environ.get(DSA_BASE_URL_ENV) or "").strip() or DEFAULT_BASE_URL
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise DsaConfigError(
            f"{DSA_BASE_URL_ENV} 必须是 http(s) 地址, 当前值无法解析"
        )
    if parsed.username or parsed.password:
        raise DsaConfigError(
            f"{DSA_BASE_URL_ENV} 不允许包含账号密码, 请改用无凭据地址"
        )
    if parsed.query or parsed.fragment:
        raise DsaConfigError(f"{DSA_BASE_URL_ENV} 不允许包含查询串或片段")
    return raw.rstrip("/")


def check_path(method: str, path: str) -> str:
    """校验并返回可转发的目标路径; 不合法时抛 DsaPathRejectedError."""
    method = (method or "").upper()
    target = path or ""
    if method not in {"GET", "POST"}:
        raise DsaPathRejectedError(
            "只读代理只允许 GET / POST, 写操作已拒绝",
            method=method,
            path=target,
        )
    if not target or len(target) > _PATH_MAX_CHARS:
        raise DsaPathRejectedError("目标路径为空或过长", method=method, path=target)
    if not target.isascii() or not target.startswith("/api/"):
        raise DsaPathRejectedError(
            "目标路径必须是以 /api/ 开头的 ASCII 路径", method=method, path=target
        )
    # 统一拒绝可能改变路由解释的字符, 不做二次解码猜测.
    if any(ch in target for ch in ("%", "\\", "?", "#", "\x00")):
        raise DsaPathRejectedError(
            "目标路径不允许编码字符、反斜杠或查询串", method=method, path=target
        )
    if any(seg in {".", ".."} for seg in target.split("/")):
        raise DsaPathRejectedError("目标路径不允许点段", method=method, path=target)
    if "//" in target:
        raise DsaPathRejectedError("目标路径不允许连续斜杠", method=method, path=target)
    for allowed_method, pattern in _ALLOWED_ROUTES:
        if allowed_method == method and pattern.fullmatch(target):
            return target
    raise DsaPathRejectedError(
        f"{method} {target} 不在 DSA 只读白名单内, 写操作与未开放端点一律拒绝",
        method=method,
        path=target,
    )


def allowed_routes_summary() -> list[dict[str, str]]:
    """白名单的展示用摘要 (按方法 + 模式)."""
    return [
        {"method": method, "pattern": pattern.pattern}
        for method, pattern in _ALLOWED_ROUTES
    ]


def sanitize_query(items: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """过滤代理自身的 path 参数并限制规模; 其余查询参数原样转发."""
    forwarded = [(key, value) for key, value in items if key != "path"]
    if len(forwarded) > _QUERY_MAX_ITEMS:
        raise DsaPathRejectedError(
            "查询参数过多", method="GET", path="?"
        )
    total = sum(len(key) + len(value) for key, value in forwarded)
    if total > _QUERY_MAX_CHARS:
        raise DsaPathRejectedError(
            "查询参数过长", method="GET", path="?"
        )
    return forwarded


async def fetch_upstream(
    base_url: str,
    method: str,
    path: str,
    *,
    query: list[tuple[str, str]] | None = None,
    json_body: object | None = None,
    timeout_s: float = DEFAULT_READ_TIMEOUT_S,
) -> UpstreamResponse:
    """向 DSA 发起一次只读请求. 网络失败统一转成 DsaUpstreamError."""
    url = f"{base_url}{path}"
    timeout = httpx.Timeout(timeout_s, connect=DEFAULT_CONNECT_TIMEOUT_S)
    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            trust_env=False,
            follow_redirects=False,
        ) as client:
            response = await client.request(
                method,
                url,
                params=query or None,
                json=json_body,
                headers={"accept": "application/json"},
            )
    except httpx.TimeoutException as exc:
        raise DsaUpstreamError(
            f"DSA 响应超时 ({int(timeout_s)}s): {exc.__class__.__name__}",
            status_code=504,
        ) from exc
    except httpx.HTTPError as exc:
        raise DsaUpstreamError(
            f"无法连接 DSA ({base_url}): {exc.__class__.__name__}",
            status_code=503,
        ) from exc
    except OSError as exc:
        raise DsaUpstreamError(
            f"无法连接 DSA ({base_url}): {exc.__class__.__name__}",
            status_code=503,
        ) from exc
    return UpstreamResponse(
        status_code=response.status_code,
        content=response.content,
        content_type=response.headers.get("content-type", ""),
    )
