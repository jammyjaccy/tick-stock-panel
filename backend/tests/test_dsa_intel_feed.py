"""DSA 资讯池 -> TSP 消息面 (backend/app/custom/dsa_analysis/intel_feed.py) 的单元测试.

覆盖:
- 质量过滤: 4 字票名条目、票名+涨跌幅榜单行、纯符号 summary、重复 title
- 时间口径: published_at(UTC)、fetched_at(北京时间)、两者皆空
- 截断: title > 120 字, snippet > 200 字
- 失败路径: 未配置 / 不可达 / 非 200 / 非 JSON -> 返回 [], 绝不抛异常
- 请求形状: 每个市场一页 50 条, scope_type=market, 8s 超时
- 个股二次核验: 接口子串过宽时, 不含名称/代码的条目要丢掉
"""
from __future__ import annotations

import json
from typing import Any

import pytest

from app.custom.dsa_analysis import intel_feed
from app.custom.dsa_analysis.client import (
    DsaConfigError,
    DsaUpstreamError,
    UpstreamResponse,
)


def _item(title: str, summary: str = "", **extra: Any) -> dict:
    row = {
        "id": 1,
        "source_name": "NewsNow 财联社热门",
        "title": title,
        "summary": summary,
        "published_at": None,
        "fetched_at": "2026-12-04T11:16:55",
        "scope_type": "market",
    }
    row.update(extra)
    return row


def _json_response(items: list[dict], status_code: int = 200) -> UpstreamResponse:
    body = json.dumps({"items": items, "total": len(items)}, ensure_ascii=False).encode()
    return UpstreamResponse(status_code=status_code, content=body, content_type="application/json")


@pytest.fixture
def upstream(monkeypatch):
    """按 query 内容返回固定 items, 并记录每次请求的 query / timeout。"""
    calls: list[dict] = []

    def _install(handler) -> list[dict]:
        async def _fake(base_url, method, path, *, query=None, json_body=None, timeout_s=0.0):
            calls.append({"method": method, "path": path, "query": list(query or []), "timeout_s": timeout_s})
            return handler(dict(query or []))

        monkeypatch.setattr(intel_feed, "fetch_upstream", _fake)
        return calls

    return _install


# ---------------------------------------------------------------- 质量过滤
def test_market_news_drops_noise_items(upstream):
    """4 字票名、票名+涨跌幅榜单行、纯符号行、重复标题都不进 prompt。"""
    upstream(lambda q: _json_response([
        # 4 字票名 (雪球热门), 长度不足
        _item("中际旭创", "-1.95% SZ"),
        # 9 字代码名 + 涨跌幅 summary: 长度过关但仍是榜单行
        _item("MINIMAX-W", "34.92% HK"),
        # title 与 summary 都是符号
        _item("──────────", "✰"),
        # 正常新闻, 重复出现两次
        _item("白酒股集体走强，贵州茅台收复1500元，创近10个月新高"),
        _item("白酒股集体走强，贵州茅台收复1500元，创近10个月新高"),
        # 正常新闻, summary 只有符号 (金十常见形态) -> 保留
        _item("SC原油主力合约日内大跌4.00%，现报597.90元/桶。", "✰"),
    ]))

    rows = asyncio_run(intel_feed.fetch_market_news())

    assert [r["title"] for r in rows] == [
        "白酒股集体走强，贵州茅台收复1500元，创近10个月新高",
        "SC原油主力合约日内大跌4.00%，现报597.90元/桶。",
    ]
    assert rows[1]["snippet"] == "✰"


def test_market_news_truncates_long_text(upstream):
    upstream(lambda q: _json_response([_item("字" * 300, "摘" * 400)]))

    (row,) = asyncio_run(intel_feed.fetch_market_news())

    assert len(row["title"]) == intel_feed.TITLE_MAX_CHARS
    assert len(row["snippet"]) == intel_feed.SNIPPET_MAX_CHARS


def test_market_news_source_carries_dsa_marker(upstream):
    upstream(lambda q: _json_response([_item("央行将开展8000亿元买断式逆回购操作")]))

    (row,) = asyncio_run(intel_feed.fetch_market_news())

    assert row["source"] == "NewsNow 财联社热门 / DSA"


# ---------------------------------------------------------------- 时间口径
def test_published_at_is_utc_and_shifted_to_beijing(upstream):
    """published_at 是 UTC 墙钟: 02:56 的快讯标题里写 10:56, 展示要给北京时间。"""
    upstream(lambda q: _json_response([
        _item("金十图示：全球主要科技与互联网公司市值变化", published_at="2026-12-04T02:56:24"),
    ]))

    (row,) = asyncio_run(intel_feed.fetch_market_news())

    assert row["published_date"] == "2026-12-04 10:56"


def test_published_at_null_falls_back_to_fetched_at_as_beijing(upstream):
    up = upstream(lambda q: _json_response([
        _item("白酒股集体走强，贵州茅台收复1500元", published_at=None, fetched_at="2026-12-04T11:16:55"),
    ]))

    (row,) = asyncio_run(intel_feed.fetch_market_news())

    # fetched_at 是 DSA 进程本地时间(北京时间), 不能再加 8 小时
    assert row["published_date"] == "2026-12-04 11:16"
    assert up  # 至少发过一次请求


def test_both_timestamps_null_yields_empty_string(upstream):
    upstream(lambda q: _json_response([
        _item("白酒股集体走强，贵州茅台收复1500元", published_at=None, fetched_at=None),
    ]))

    (row,) = asyncio_run(intel_feed.fetch_market_news())

    assert row["published_date"] == ""


def test_items_sorted_by_time_descending(upstream):
    upstream(lambda q: _json_response([
        _item("央行将开展8000亿元买断式逆回购操作", published_at="2026-12-04T01:00:00"),
        _item("券商晨会精华：DeepSeek+昇腾引领，国模配国芯加速", published_at="2026-12-04T03:00:00"),
    ]))

    rows = asyncio_run(intel_feed.fetch_market_news())

    assert rows[0]["title"] == "券商晨会精华：DeepSeek+昇腾引领，国模配国芯加速"


def test_items_with_published_at_rank_before_fetched_at_only(upstream):
    """有真实 published_at 的条目必须排在只有 fetched_at 的条目前面。

    财联社的 published_at 全为 null, 回落成 fetched_at (刚抓取的时刻) 后会把
    "没有发布时间"变成"最新", 实测会把 8 个位置全占掉。
    """
    upstream(lambda q: _json_response([
        # 同一来源, 无发布时间 (回落 fetched_at = 11:16, 比下面那条新)
        _item("券商晨会精华：DeepSeek+昇腾引领，国模配国芯加速", published_at=None),
        # 同一来源, 有真实发布时间但更早
        _item("白酒股集体走强，贵州茅台收复1500元", published_at="2026-12-04T02:15:00"),
    ]))

    rows = asyncio_run(intel_feed.fetch_market_news())

    assert [r["title"] for r in rows] == [
        "白酒股集体走强，贵州茅台收复1500元",
        "券商晨会精华：DeepSeek+昇腾引领，国模配国芯加速",
    ]


def test_market_news_caps_each_source(upstream):
    """单个来源最多 3 条: 4 条同源 + 2 条另一源, limit=5 时应为 3+2。"""
    def _bulk(prefix: str, source: str, count: int) -> list[dict]:
        return [
            _item(
                f"{prefix}第{i}条新闻标题足够长了",
                source_name=source,
                published_at=f"2026-12-04T0{i}:30:00",
            )
            for i in range(1, count + 1)
        ]

    upstream(lambda q: _json_response(
        _bulk("财联社", "NewsNow 财联社热门", 4) + _bulk("金十数据", "NewsNow 金十数据", 2)
    ))

    rows = asyncio_run(intel_feed.fetch_market_news(limit=5))

    sources = [r["source"] for r in rows]
    assert len(rows) == 5
    assert sources.count("NewsNow 财联社热门 / DSA") == 3
    assert sources.count("NewsNow 金十数据 / DSA") == 2
    # 被削掉的是同一来源里最旧的那条 (第1条 = 01:30)
    assert "财联社第1条新闻标题足够长了" not in [r["title"] for r in rows]


def test_symbol_news_not_capped_by_source(upstream):
    """个股资讯总量很小, 同一家的多条相关资讯不得被来源上限削掉。"""
    upstream(lambda q: _json_response([
        _item("白酒股集体走强，贵州茅台收复1500元", published_at="2026-12-04T02:15:00"),
        _item("贵州茅台获主力资金净流入4.20亿元", published_at="2026-12-04T02:40:00"),
        _item("贵州茅台创近10个月新高，机构上调目标价", published_at="2026-12-04T02:50:00"),
        _item("贵州茅台今日大宗交易成交1.2亿元", published_at="2026-12-04T02:55:00"),
    ]))

    rows = asyncio_run(intel_feed.fetch_symbol_news("600519.SH", "贵州茅台", limit=4))

    assert len(rows) == 4


# ---------------------------------------------------------------- 请求形状
def test_market_news_requests_each_market_one_page(upstream):
    calls = upstream(lambda q: _json_response([_item("央行将开展8000亿元买断式逆回购操作")]))

    rows = asyncio_run(intel_feed.fetch_market_news(markets=("cn", "global"), limit=3))

    assert [c["path"] for c in calls] == [intel_feed.ITEMS_PATH] * 2
    assert [dict(c["query"])["market"] for c in calls] == ["cn", "global"]
    for call in calls:
        query = dict(call["query"])
        assert query["scope_type"] == "market"
        assert query["page_size"] == str(intel_feed.PAGE_SIZE)
        assert call["timeout_s"] == intel_feed.REQUEST_TIMEOUT_S == 8.0
    # 同一 title 去重后只剩一条
    assert len(rows) == 1


def test_market_news_respects_limit(upstream):
    upstream(lambda q: _json_response([
        _item(f"第{i}条市场新闻标题够长可以过关", published_at=f"2026-12-04T0{i}:00:00") for i in range(1, 6)
    ]))

    rows = asyncio_run(intel_feed.fetch_market_news(limit=2))

    assert len(rows) == 2
    assert set(rows[0]) == {"title", "snippet", "source", "published_date"}


# ---------------------------------------------------------------- 失败路径
def test_dsa_unreachable_returns_empty_without_raising(monkeypatch):
    async def _boom(*args, **kwargs):
        raise DsaUpstreamError("无法连接 DSA", status_code=503)

    monkeypatch.setattr(intel_feed, "fetch_upstream", _boom)

    assert asyncio_run(intel_feed.fetch_market_news()) == []


def test_dsa_not_configured_returns_empty(monkeypatch):
    def _bad_base_url():
        raise DsaConfigError("DSA_BASE_URL 非法")

    monkeypatch.setattr(intel_feed, "resolve_base_url", _bad_base_url)

    assert asyncio_run(intel_feed.fetch_market_news()) == []
    assert asyncio_run(intel_feed.fetch_symbol_news("600519", "贵州茅台")) == []


def test_non_200_and_broken_payload_return_empty(upstream):
    upstream(lambda q: _json_response([_item("央行将开展8000亿元买断式逆回购操作")], status_code=500))
    assert asyncio_run(intel_feed.fetch_market_news()) == []

    upstream(lambda q: UpstreamResponse(status_code=200, content=b"<html>", content_type="text/html"))
    assert asyncio_run(intel_feed.fetch_market_news()) == []

    upstream(lambda q: UpstreamResponse(status_code=200, content=b'{"items": "oops"}', content_type="application/json"))
    assert asyncio_run(intel_feed.fetch_market_news()) == []


# ---------------------------------------------------------------- 个股
def test_symbol_news_queries_name_then_code_and_verifies_hits(upstream):
    """接口按子串返回, 二次核验只保留真的出现名称/代码的条目。"""
    def handler(query: dict) -> UpstreamResponse:
        if query.get("query") == "贵州茅台":
            return _json_response([
                _item("白酒股集体走强，贵州茅台收复1500元，创近10个月新高"),
                # 接口子串命中但正文没提茅台 (模拟过宽匹配)
                _item("五粮液获主力资金净流入居首，白酒板块午后拉升"),
            ])
        if query.get("query") == "600519":
            return _json_response([
                _item("贵州茅台获主力资金净流入4.20亿元"),
            ])
        return _json_response([])

    calls = upstream(handler)

    rows = asyncio_run(intel_feed.fetch_symbol_news("600519.SH", "贵州茅台"))

    assert [dict(c["query"])["query"] for c in calls] == ["贵州茅台", "600519"]
    assert [r["title"] for r in rows] == [
        "白酒股集体走强，贵州茅台收复1500元，创近10个月新高",
        "贵州茅台获主力资金净流入4.20亿元",
    ]


def test_symbol_news_without_name_queries_code_only(upstream):
    calls = upstream(lambda q: _json_response([
        _item("600519 当日获融资净买入 3.1 亿元"),
    ]))

    rows = asyncio_run(intel_feed.fetch_symbol_news("600519.SH", None))

    assert [dict(c["query"])["query"] for c in calls] == ["600519"]
    assert len(rows) == 1


def test_symbol_news_without_match_returns_empty(upstream):
    """库里没有该标的资讯时返回 [], 不拿大盘新闻凑数。"""
    upstream(lambda q: _json_response([
        _item("券商晨会精华：DeepSeek+昇腾引领，国模配国芯加速"),
    ]))

    assert asyncio_run(intel_feed.fetch_symbol_news("000815.SZ", "美利云")) == []


def test_symbol_news_drops_quote_row_of_same_name(upstream):
    """名称命中的雪球热门榜单行 (票名 + 涨跌幅) 仍要被挡掉。"""
    upstream(lambda q: _json_response([
        _item("贵州茅台", "1.79% SH"),
    ]))

    assert asyncio_run(intel_feed.fetch_symbol_news("600519.SH", "贵州茅台")) == []


# ---------------------------------------------------------------- 小工具
def asyncio_run(coro):
    import asyncio

    return asyncio.run(coro)
