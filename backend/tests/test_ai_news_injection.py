"""DSA 资讯池注入 AI 分析的消息面测试.

覆盖:
- 大盘复盘 _build_user_prompt: 传 news 时不再出现「暂无新闻数据」降级文案
- 大盘复盘 meta 事件: 带 news_source (provider=dsa, count=N); 取不到时为 None
- 个股分析 _build_user_prompt: 有资讯出现「近期相关资讯(来自 DSA 资讯池)」, 没有就完全不出现
- 个股分析 meta 事件: 带 news_source
- 系统提示词第 5 节: 有资讯/无资讯两种分支都在, 不再写死「本期无直接新闻数据输入」
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import polars as pl
import pytest

from app.services import market_recap, stock_analyzer
from app.services.market_recap import _build_user_prompt as recap_user_prompt
from app.services.stock_analyzer import _SYSTEM_PROMPT as STOCK_SYSTEM_PROMPT
from app.services.stock_analyzer import _build_user_prompt as stock_user_prompt

NEWS = [
    {
        "title": "白酒股集体走强，贵州茅台收复1500元，创近10个月新高",
        "snippet": "",
        "source": "NewsNow 华尔街见闻快讯 / DSA",
        "published_date": "2026-12-04 10:15",
    },
    {
        "title": "主力资金流向前十大个股",
        "snippet": "贵州茅台获主力资金净流入4.20亿元",
        "source": "NewsNow 金十数据 / DSA",
        "published_date": "2026-12-04 10:40",
    },
]

OVERVIEW = {
    "as_of": "2026-12-04",
    "indices": [],
    "emotion": {"score": 55, "label": "震荡"},
    "breadth": {"up": 100, "down": 80, "flat": 10},
    "amount": {"total": 1.5e12},
    "limit": {"limit_up": 50},
}

KLINE_TAIL = [{"date": "2026-12-04", "close": 1500.0}]


# ---------------------------------------------------------------- 大盘复盘 prompt
def test_recap_prompt_uses_real_news_and_drops_fallback_line():
    prompt = recap_user_prompt(OVERVIEW, NEWS, "")

    assert "暂无新闻数据" not in prompt
    assert "## 近期市场新闻" in prompt
    assert "白酒股集体走强" in prompt
    assert "NewsNow 华尔街见闻快讯 / DSA" in prompt
    assert "2026-12-04 10:15" in prompt


def test_recap_prompt_without_news_keeps_fallback_line():
    prompt = recap_user_prompt(OVERVIEW, [], "")

    assert "暂无新闻数据" in prompt


def test_recap_prompt_caps_news_at_eight_entries():
    many = [
        {
            "title": f"第{i}条市场新闻标题足够长了",
            "snippet": "",
            "source": "DSA",
            "published_date": "",
        }
        for i in range(12)
    ]
    prompt = recap_user_prompt(OVERVIEW, many, "")

    assert "第7条" in prompt
    assert "第8条" not in prompt


# ---------------------------------------------------------------- 大盘复盘 meta
async def _collect_stream(agen) -> list[dict]:
    return [json.loads(evt) async for evt in agen]


@pytest.fixture
def recap_env(monkeypatch, tmp_path):
    """把复盘的外部依赖都换成可控桩: 总览 / 龙虎榜 / 竞价 / LLM。"""
    monkeypatch.setattr(market_recap, "build_market_overview", lambda *a, **k: dict(OVERVIEW))
    monkeypatch.setattr("app.services.dragon_tiger.build_recap_context", lambda data_dir: "")
    monkeypatch.setattr("app.services.auction_benchmark.build_recap_context", lambda data_dir: "")

    captured: list[list[dict]] = []

    async def _fake_stream(messages, **kwargs):
        captured.append(messages)
        yield "正文"

    monkeypatch.setattr("app.services.ai_provider.stream_ai_text", _fake_stream)
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    return repo, captured


async def test_recap_meta_carries_news_source_and_prompt(monkeypatch, recap_env):
    repo, captured = recap_env

    async def _fake_news():
        return list(NEWS)

    monkeypatch.setattr(market_recap, "_load_market_news", _fake_news)

    events = await _collect_stream(market_recap.recap_market_stream(repo))

    meta = next(e for e in events if e["type"] == "meta")
    assert meta["news_source"] == {"provider": "dsa", "count": 2}
    user_prompt = captured[-1][1]["content"]
    assert "白酒股集体走强" in user_prompt
    assert "暂无新闻数据" not in user_prompt


async def test_recap_meta_news_source_none_when_dsa_empty(monkeypatch, recap_env):
    repo, captured = recap_env

    async def _empty_news():
        return []

    monkeypatch.setattr(market_recap, "_load_market_news", _empty_news)

    events = await _collect_stream(market_recap.recap_market_stream(repo))

    meta = next(e for e in events if e["type"] == "meta")
    assert meta["news_source"] is None
    assert "暂无新闻数据" in captured[-1][1]["content"]


async def test_recap_uses_explicit_news_and_skips_loader(monkeypatch, recap_env):
    """调用方显式传 news 时不再重复取数 (日志/耗时都不该有第二次请求)。"""
    repo, captured = recap_env
    called: list[bool] = []

    async def _boom():
        called.append(True)
        return []

    monkeypatch.setattr(market_recap, "_load_market_news", _boom)

    await _collect_stream(market_recap.recap_market_stream(repo, news=list(NEWS)))

    assert called == []
    assert "白酒股集体走强" in captured[-1][1]["content"]


# ---------------------------------------------------------------- 个股 prompt
def _stock_prompt(**kwargs) -> str:
    return stock_user_prompt(
        kline_tail=KLINE_TAIL,
        fins={"metrics": [], "income": []},
        levels={},
        close=1500.0,
        symbol="600519.SH",
        focus="",
        **kwargs,
    )


def test_stock_prompt_injects_news_section():
    prompt = _stock_prompt(news=NEWS)

    assert "## 近期相关资讯(来自 DSA 资讯池)" in prompt
    assert "白酒股集体走强" in prompt
    assert "贵州茅台获主力资金净流入4.20亿元" in prompt
    # 来源 + 时间与标题同段, 便于模型引用出处
    assert "(NewsNow 金十数据 / DSA / 2026-12-04 10:40)" in prompt


def test_stock_prompt_without_news_has_no_section():
    for empty in (None, []):
        prompt = _stock_prompt(news=empty)
        assert "近期相关资讯" not in prompt
        assert "DSA" not in prompt


def test_stock_system_prompt_is_conditional():
    assert "本期无直接新闻数据输入" not in STOCK_SYSTEM_PROMPT
    assert "近期相关资讯(来自 DSA 资讯池)" in STOCK_SYSTEM_PROMPT
    assert "没有这一段" in STOCK_SYSTEM_PROMPT
    # 无资讯分支仍要求标注推断
    assert "[推断]" in STOCK_SYSTEM_PROMPT


# ---------------------------------------------------------------- 个股 meta
@pytest.fixture
def stock_env(monkeypatch, tmp_path):
    df = pl.DataFrame({
        "date": ["2026-12-03", "2026-12-04"],
        "open": [1480.0, 1490.0],
        "high": [1500.0, 1520.0],
        "low": [1470.0, 1485.0],
        "close": [1490.0, 1500.0],
        "raw_close": [1490.0, 1500.0],
        "volume": [1.0e6, 1.2e6],
    })
    monkeypatch.setattr(stock_analyzer, "_load_kline", lambda repo, symbol: df)
    monkeypatch.setattr(stock_analyzer, "_load_financials", lambda data_dir, symbol: {})
    monkeypatch.setattr(stock_analyzer, "compute_levels", lambda df: {})

    captured: list[list[dict]] = []

    async def _fake_stream(messages, **kwargs):
        captured.append(messages)
        yield "正文"

    monkeypatch.setattr("app.services.ai_provider.stream_ai_text", _fake_stream)
    repo = SimpleNamespace(
        resolve_asset_type=lambda symbol: "stock",
        store=SimpleNamespace(data_dir=tmp_path),
    )
    return repo, tmp_path, captured


async def test_stock_meta_carries_news_source(stock_env):
    repo, data_dir, captured = stock_env

    events = await _collect_stream(
        stock_analyzer.analyze_stock_stream(repo, data_dir, "600519.SH", "", NEWS)
    )

    meta = next(e for e in events if e["type"] == "meta")
    assert meta["news_source"] == {"provider": "dsa", "count": 2}
    assert "近期相关资讯" in captured[-1][1]["content"]


async def test_stock_meta_news_source_none_without_news(stock_env):
    repo, data_dir, captured = stock_env

    events = await _collect_stream(
        stock_analyzer.analyze_stock_stream(repo, data_dir, "600519.SH", "")
    )

    meta = next(e for e in events if e["type"] == "meta")
    assert meta["news_source"] is None
    assert "近期相关资讯" not in captured[-1][1]["content"]
