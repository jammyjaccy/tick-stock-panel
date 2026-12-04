"""从 DSA 资讯池取新闻, 归一化成 TSP AI 分析可直接吃的样子.

DSA 是独立部署的只读服务, 地址只认 DSA_BASE_URL. 本模块 fail-open:
DSA 未配置 / 不可达 / 超时 / 返回异常, 一律返回 [], 调用方的降级文案原样保留.

数据来源: DSA 的 GET /api/v1/intelligence/items (已在 client.py 白名单内)。
本模块不新建 httpx 客户端, 一律走 client.resolve_base_url + client.fetch_upstream,
以免绕过只读白名单。

质量约束 (资讯池里有机器抓来的"票名 + 涨跌幅"条目, 直接塞 prompt 只会污染上下文):
  - title 去空白后不足 8 字直接丢 (挡掉雪球热门的 4 字票名条目);
  - title 与 snippet 都没有实义字符 (如 summary 只有 "✰") 的丢掉;
  - 同一 title 只保留一条。

来源与排序约束 (大盘消息面靠这几条保证视角不是单一的):
  - 有真实 published_at 的条目排在只有 fetched_at 的条目前面;
  - 同一个来源最多 3 条 (否则 8 个位置会被财联社一家吃光)。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

from app.market_time import CN_TZ

from .client import (
    DsaConfigError,
    DsaPathRejectedError,
    DsaUpstreamError,
    fetch_upstream,
    resolve_base_url,
)

logger = logging.getLogger(__name__)

ITEMS_PATH = "/api/v1/intelligence/items"

# 单次请求上限: 复盘/个股分析是交互式生成, 首屏等待不能被资讯池拖住。
REQUEST_TIMEOUT_S = 8.0
PAGE_SIZE = 50

TITLE_MAX_CHARS = 120
SNIPPET_MAX_CHARS = 200
# 低于该长度的 title 不可能是新闻标题, 只可能是抓来的票名/榜单行。
TITLE_MIN_CHARS = 8

# "-1.95% SZ" / "34.92% HK" / "8.2841% NASDAQ" 这类 summary 只出现在
# 雪球热门的"票名 + 涨跌幅"榜单行上 (实测 12 条全部命中), 对复盘没有任何信息量。
_QUOTE_ROW_SUMMARY = re.compile(r"^[+-]?\d+(?:\.\d+)?%\s+[A-Z]{2,6}$")

# 来源标注后缀: 让读者一眼看出这段话不是 TSP 自有数据。
SOURCE_SUFFIX = "/ DSA"
_FALLBACK_SOURCE = "DSA"


def _clean(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _has_meaning(text: str) -> bool:
    """是否含实义字符 (字母/数字/汉字); 纯符号串如 "✰"、"-"、"----" 不算。"""
    return any(ch.isalnum() for ch in text)


def _parse_ts(value: Any, *, assume_utc: bool) -> datetime | None:
    """解析 DSA 时间戳, 统一折算成北京时间; 失败返回 None 而不是抛异常。

    DSA 两个时间字段的时区语义不同 (实测):
      - published_at 是无时区的 UTC 墙钟 (标题写 "10:56" 的快讯, published_at 为 02:56);
      - fetched_at 是无时区的北京时间 (DSA 进程本地时间, 与 /api/health 的 timestamp 同源)。
    TSP 全仓按北京时间展示, 故按字段各自的语义加时区再折算; 带偏移量的值直接按偏移量折算。
    不区分的话早间新闻会显示成凌晨, 读者会误判消息时效。
    """
    text = _clean(value)
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC if assume_utc else CN_TZ)
    try:
        return parsed.astimezone(CN_TZ)
    except (OverflowError, OSError, ValueError):
        return None


def _published_ts(item: dict) -> datetime | None:
    return _parse_ts(item.get("published_at"), assume_utc=True)


def _fetched_ts(item: dict) -> datetime | None:
    return _parse_ts(item.get("fetched_at"), assume_utc=False)


def _fmt_ts(moment: datetime | None) -> str:
    return moment.strftime("%Y-%m-%d %H:%M") if moment else ""


def _sort_key(item: dict) -> tuple[int, float]:
    """排序键: 有真实 published_at 的排在前面, 同组内按时间戳倒序。

    不能只按 "published_at 或 fetched_at" 排序: 财联社这批条目的 published_at 全为
    null, 回落成 fetched_at (刚抓取的时刻) 后会永远压过有真实发布时间的条目 —— 实测
    8 个位置全被同一家吃光, 语义也反了 (越是没有时间戳的越"新")。
    所以先按"有没有发布时间"分组 (有=1, 排前), 组内才比时间。
    """
    published = _published_ts(item)
    if published is not None:
        return (1, published.timestamp())
    fetched = _fetched_ts(item)
    return (0, fetched.timestamp() if fetched else 0.0)


def _source_label(item: dict) -> str:
    name = _clean(item.get("source_name")) or _clean(item.get("source"))
    return f"{name} {SOURCE_SUFFIX}" if name else _FALLBACK_SOURCE


def _normalize_item(item: dict) -> dict | None:
    """单条归一化; 不合格返回 None (质量过滤的唯一入口)。"""
    title = _clean(item.get("title"))
    if len(title) < TITLE_MIN_CHARS:
        return None
    snippet = _clean(item.get("summary"))
    if _QUOTE_ROW_SUMMARY.match(snippet):
        return None
    if not (_has_meaning(title) or _has_meaning(snippet)):
        return None
    return {
        "title": title[:TITLE_MAX_CHARS],
        "snippet": snippet[:SNIPPET_MAX_CHARS],
        "source": _source_label(item),
        "published_date": _fmt_ts(_published_ts(item) or _fetched_ts(item)),
    }


def _normalize_many(
    raw_items: list[dict],
    *,
    limit: int,
    required_terms: tuple[str, ...] = (),
    per_source_limit: int | None = 3,
) -> list[dict]:
    """排序 + 质量过滤 + 去重 + 来源均衡 + 截断。

    required_terms 非空时, 原始条目的 title/summary 必须真的出现其中之一
    (DSA 的 query 是粗粒度子串匹配, 结果可能过宽, 这里二次核验)。

    per_source_limit: 单个来源最多保留几条。财联社一次能占满全部位置, 消息面就只剩
    一家视角 —— 那不是"嗂信息"。超过上限的跳过继续往后取, 直到凑满 limit 或没候选。
    None 表示不限 (个股这种总量 0-5 条的链路不应被上限削掉)。
    """
    if limit <= 0:
        return []
    out: list[dict] = []
    seen: set[str] = set()
    source_counts: dict[str, int] = {}
    for item in sorted(raw_items, key=_sort_key, reverse=True):
        if not isinstance(item, dict):
            continue
        if required_terms:
            haystack = f"{_clean(item.get('title'))}\n{_clean(item.get('summary'))}"
            if not any(term and term in haystack for term in required_terms):
                continue
        row = _normalize_item(item)
        if row is None or row["title"] in seen:
            continue
        source = row["source"]
        if per_source_limit is not None and source_counts.get(source, 0) >= per_source_limit:
            continue
        seen.add(row["title"])
        source_counts[source] = source_counts.get(source, 0) + 1
        out.append(row)
        if len(out) >= limit:
            break
    return out


async def _fetch_items(query: list[tuple[str, str]]) -> list[dict]:
    """取一页资讯; 任何失败都静默返回 [] 并留一行 warning。"""
    try:
        base_url = resolve_base_url()
        upstream = await fetch_upstream(
            base_url,
            "GET",
            ITEMS_PATH,
            query=query,
            timeout_s=REQUEST_TIMEOUT_S,
        )
    except (DsaConfigError, DsaPathRejectedError) as exc:
        logger.warning("DSA 资讯池不可用 (跳过消息面注入): %s", exc)
        return []
    except DsaUpstreamError as exc:
        logger.warning("DSA 资讯池请求失败 (跳过消息面注入): %s", exc)
        return []

    if upstream.status_code != 200:
        logger.warning(
            "DSA 资讯池返回 HTTP %s (跳过消息面注入)", upstream.status_code
        )
        return []

    try:
        payload = json.loads(upstream.content or b"{}")
    except (ValueError, UnicodeDecodeError):
        logger.warning("DSA 资讯池返回非 JSON (跳过消息面注入)")
        return []

    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def _page_query(**extra: str) -> list[tuple[str, str]]:
    query = [("scope_type", "market"), ("page_size", str(PAGE_SIZE))]
    query.extend(extra.items())
    return query


async def fetch_market_news(
    *,
    markets: tuple[str, ...] = ("cn", "global"),
    limit: int = 8,
) -> list[dict]:
    """大盘消息面: 按 markets 顺序各取一页, 合并后按时间倒序取前 limit 条。

    返回固定四键 {title, snippet, source, published_date}, 与
    services.market_recap._build_user_prompt 读取的形状一致。
    """
    if limit <= 0:
        return []
    collected: list[dict] = []
    for market in markets:
        collected.extend(await _fetch_items(_page_query(market=market)))
    return _normalize_many(collected, limit=limit)


def _symbol_queries(symbol: str, name: str | None) -> tuple[list[str], tuple[str, ...]]:
    """个股查询词与二次核验词: 名称 + 6 位代码 (去掉 .SH/.SZ 等后缀)。"""
    digits = "".join(ch for ch in _clean(symbol) if ch.isdigit())
    code = digits[:6] if len(digits) >= 6 else ""
    clean_name = _clean(name)
    queries = [term for term in (clean_name, code) if term]
    return queries, tuple(queries)


async def fetch_symbol_news(
    symbol: str,
    name: str | None,
    *,
    limit: int = 5,
) -> list[dict]:
    """个股消息面: 按名称与 6 位代码各查一遍, 合并去重后只保留真的提到该标的的条目。

    一条都没有就返回 [], 不拿大盘新闻凑数。name 为 None 时只按代码查。
    """
    if limit <= 0:
        return []
    queries, required = _symbol_queries(symbol, name)
    if not queries:
        return []
    collected: list[dict] = []
    for term in queries:
        collected.extend(await _fetch_items(_page_query(query=term)))
    # 个股本来就只有 0-3 条, 不施加来源上限 (否则同一家的两条相关资讯会被剔掉)
    return _normalize_many(
        collected, limit=limit, required_terms=required, per_source_limit=None
    )
