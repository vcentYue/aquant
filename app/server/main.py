"""A股量化投研一体化平台 · FastAPI 应用入口。"""
from __future__ import annotations

import asyncio
import math
import os
from datetime import datetime, timedelta

from fastapi import FastAPI, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import backtest as bt
from . import datasource as ds
from . import docs as doclib
from . import indicators as ind_lib
from . import limit_tracking as lt
from . import news as newslib
from . import screener
from . import timecal

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(BASE_DIR, "web")

app = FastAPI(title="A股量化投研一体化平台", version="1.0.0")
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


@app.middleware("http")
async def no_cache(request: Request, call_next):
    resp = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static"):
        resp.headers["Cache-Control"] = "no-store, max-age=0"
    return resp

_overview_cache: dict = {"ts": 0, "data": None}
_warm_task: asyncio.Task | None = None


@app.on_event("startup")
async def _startup_warm():
    global _warm_task
    _warm_task = asyncio.create_task(ds.warm_up())


@app.get("/")
async def index():
    return FileResponse(os.path.join(WEB_DIR, "index.html"))


@app.get("/api/health")
async def health():
    return {"status": "ok", "time": ds.now_str(), "data": ds.source_snapshot()}


# ---------------------------------------------------------------- 总览
@app.get("/api/overview")
async def overview():
    if _overview_cache["data"] and (datetime.now().timestamp() - _overview_cache["ts"] < 60):
        return _overview_cache["data"]
    try:
        indices, breadth, market, fast_news = await _gather(
            ds.get_index_quotes(), ds.get_breadth(), ds.get_market_list(12), ds.get_fast_news(40)
        )
        hs300 = await ds.get_kline("000300", 320, is_index=True)
        news_items = newslib.enrich(fast_news)
        news_sum = newslib.summarize(news_items)

        industries = {}
        for row in market["rows"]:
            name = row.get("industry") or "其他"
            if not row.get("pct") is not None:
                continue
            it = industries.setdefault(name, {"industry": name, "pct": [], "amount": 0, "count": 0})
            it["pct"].append(row["pct"])
            it["amount"] += row.get("amount") or 0
            it["count"] += 1
        ind_list = []
        for it in industries.values():
            if it["count"] < 5:
                continue
            ind_list.append(
                {
                    "industry": it["industry"],
                    "avg_pct": round(sum(it["pct"]) / len(it["pct"]), 2),
                    "count": it["count"],
                    "amount_yi": round(it["amount"] / 1e8, 1),
                }
            )
        ind_list.sort(key=lambda x: x["avg_pct"], reverse=True)
        sector_list = await ds.get_industries()
        if sector_list:
            ind_list = sector_list

        risk = _market_risk(hs300["bars"], breadth, indices)
        data = {
            "indices": indices,
            "breadth": breadth,
            "industries": ind_list[:12],
            "industry_bottom": ind_list[-6:][::-1],
            "news": news_items[:12],
            "news_summary": news_sum,
            "risk": risk,
            "market_source": market["source"],
            "market_updated": market["updated"],
            "market_count": len(market["rows"]),
            "data_status": ds.source_snapshot(),
        }
        _overview_cache.update({"ts": datetime.now().timestamp(), "data": data})
        return data
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


async def _gather(*aws):
    import asyncio

    return await asyncio.gather(*aws)


def _market_risk(bars, breadth, indices):
    pct = [b.get("pct") or 0 for b in bars]
    rets = [p / 100 for p in pct[1:]]
    vols = []
    for i in range(20, len(rets) + 1):
        seg = rets[i - 20 : i]
        m = sum(seg) / len(seg)
        vols.append(math.sqrt(sum((x - m) ** 2 for x in seg) / len(seg)) * math.sqrt(252))
    vol20 = vols[-1] if vols else 0
    rank = sum(1 for v in vols if v < vol20) / len(vols) if vols else 0
    closes = [b["close"] for b in bars]
    ma20 = sum(closes[-20:]) / 20
    ma60 = sum(closes[-60:]) / 60 if len(closes) >= 60 else ma20
    last = closes[-1]
    up, down, flat = breadth["up"], breadth["down"], breadth.get("flat", 0)
    total = up + down + flat or 1
    up_ratio = up / total
    warnings = []
    if down / total > 0.6:
        warnings.append({"level": "high", "text": f"全市场 {down} 家下跌，普跌格局"})
    if breadth.get("limit_down", 0) >= 20:
        warnings.append({"level": "high", "text": f"跌停 {breadth['limit_down']} 家，注意流动性风险"})
    if rank > 0.8:
        warnings.append({"level": "medium", "text": f"指数波动率处于历史 {rank:.0%} 分位"})
    if last < ma60:
        warnings.append({"level": "medium", "text": "沪深300 位于 60 日均线下方，中期趋势偏弱"})
    if up_ratio > 0.7:
        warnings.append({"level": "low", "text": "上涨家数占优，情绪偏暖"})
    if not warnings:
        warnings.append({"level": "low", "text": "市场情绪中性，暂无极端信号"})

    trend = "上升" if last > ma20 > ma60 else ("下降" if last < ma20 < ma60 else "震荡")
    score = 50 + (up_ratio - 0.5) * 70 + (1 - rank) * 15
    score += 8 if trend == "上升" else (-8 if trend == "下降" else 0)
    score -= min(20, breadth.get("limit_down", 0) * 0.8)
    score = int(max(0, min(100, score)))
    label = "偏热" if score >= 70 else ("偏冷" if score <= 35 else "中性")
    return {
        "score": score,
        "label": label,
        "trend": trend,
        "vol20": round(vol20, 4),
        "vol_percentile": round(rank, 3),
        "up_ratio": round(up_ratio, 3),
        "ma20": round(ma20, 2),
        "ma60": round(ma60, 2),
        "warnings": warnings,
    }


# ---------------------------------------------------------------- 搜索 / 行情
@app.get("/api/search")
async def search(q: str = Query("", min_length=0)):
    return {"items": await ds.suggest(q)}


@app.get("/api/quote")
async def quote(code: str):
    try:
        return await ds.get_quote(code)
    except Exception as e:
        return JSONResponse(status_code=400, content={"error": str(e)})


@app.get("/api/analysis")
async def analysis(code: str, days: int = Query(280, ge=60, le=800)):
    try:
        kl = await ds.get_kline(code, max(days + 60, 320))
        q = await ds.get_quote(code)
        bars = kl["bars"]
        ind, latest = ind_lib.compute_all(bars, q)
        signals = ind_lib.detect_signals(bars, ind)
        profile = ind_lib.build_profile(bars, ind, q, code)
        anns, = await _gather(ds.get_announcements(code, 5))
        anns = newslib.enrich(anns)
        series = {k: [ind_lib._r(x) for x in v] for k, v in ind.items()}
        return {
            "code": kl["code"],
            "name": kl["name"] or q.get("name"),
            "industry": ds.SAMPLE_STOCKS.get(ds.normalize_code(code), ("", "综合"))[1],
            "source": "sample" if kl["source"] == "sample" or q.get("source") == "sample" else "akshare",
            "quote": q,
            "bars": bars,
            "series": series,
            "latest": latest,
            "signals": signals,
            "profile": profile,
            "announcements": anns,
            "updated": ds.now_str(),
        }
    except Exception as e:
        return JSONResponse(status_code=400, content={"error": str(e)})


# ---------------------------------------------------------------- 回测
class BacktestReq(BaseModel):
    code: str
    strategy: str = "ma_cross"
    params: dict = Field(default_factory=dict)
    start: str = ""
    end: str = ""
    capital: float = 100000
    commission: float = 0.00025
    transfer_fee: float = 0.00002
    slippage_bp: float = 3.0


@app.get("/api/strategies")
async def strategies():
    return {
        "items": [
            {
                "id": "ma_cross",
                "name": "双均线趋势",
                "desc": "快线上穿慢线且趋势强度>2%时持有，跌破离场（配套1 §2.1）",
                "params": [
                    {"key": "fast", "label": "快线", "default": 20, "min": 3, "max": 60, "step": 1},
                    {"key": "slow", "label": "慢线", "default": 60, "min": 10, "max": 250, "step": 1},
                    {"key": "trend_filter", "label": "趋势过滤", "default": True, "type": "bool"},
                ],
            },
            {
                "id": "boll_reversion",
                "name": "布林带均值回归",
                "desc": "收盘跌破下轨买入，回到中轨卖出（配套1 §2.2）",
                "params": [
                    {"key": "n", "label": "周期", "default": 20, "min": 5, "max": 120, "step": 1},
                    {"key": "k", "label": "标准差倍数", "default": 2.0, "min": 1.0, "max": 3.5, "step": 0.1},
                ],
            },
            {
                "id": "kdj_cross",
                "name": "KDJ 超卖金叉",
                "desc": "K<20 金叉买入，K>80 死叉卖出（配套8）",
                "params": [
                    {"key": "n", "label": "RSV 周期", "default": 9, "min": 3, "max": 34, "step": 1},
                    {"key": "m1", "label": "K 平滑", "default": 3, "min": 2, "max": 9, "step": 1},
                    {"key": "m2", "label": "D 平滑", "default": 3, "min": 2, "max": 9, "step": 1},
                    {"key": "oversold", "label": "超卖线", "default": 20, "min": 5, "max": 40, "step": 1},
                    {"key": "overbought", "label": "超买线", "default": 80, "min": 60, "max": 95, "step": 1},
                ],
            },
            {
                "id": "macd_cross",
                "name": "MACD 金叉",
                "desc": "DIF 上穿 DEA 买入，下穿卖出，可限定零轴下方（配套9）",
                "params": [
                    {"key": "fast", "label": "快线 EMA", "default": 12, "min": 3, "max": 30, "step": 1},
                    {"key": "slow", "label": "慢线 EMA", "default": 26, "min": 10, "max": 60, "step": 1},
                    {"key": "signal", "label": "信号线", "default": 9, "min": 3, "max": 20, "step": 1},
                    {"key": "zero_filter", "label": "仅零轴下方买入", "default": False, "type": "bool"},
                ],
            },
            {
                "id": "expma_cross",
                "name": "EXPMA 双线",
                "desc": "EXPMA 快慢线金叉持有、死叉离场（配套13）",
                "params": [
                    {"key": "fast", "label": "快线", "default": 12, "min": 3, "max": 60, "step": 1},
                    {"key": "slow", "label": "慢线", "default": 50, "min": 10, "max": 200, "step": 1},
                ],
            },
            {
                "id": "breakout",
                "name": "唐奇安突破",
                "desc": "收盘突破 N 日高点买入，跌破 M 日低点离场",
                "params": [
                    {"key": "lookback", "label": "突破周期", "default": 20, "min": 5, "max": 120, "step": 1},
                    {"key": "exit_lookback", "label": "离场周期", "default": 10, "min": 3, "max": 60, "step": 1},
                ],
            },
        ]
    }


@app.post("/api/backtest")
async def run_backtest(req: BacktestReq):
    try:
        code = ds.normalize_code(req.code)
        if not code:
            raise ValueError("请输入有效的 6 位股票代码")
        end = req.end or datetime.now().strftime("%Y-%m-%d")
        start = req.start or (datetime.now() - timedelta(days=365)).strftime("%Y-%m-%d")
        try:
            span = (datetime.strptime(end, "%Y-%m-%d") - datetime.strptime(start, "%Y-%m-%d")).days
        except ValueError:
            raise ValueError("日期格式应为 YYYY-MM-DD")
        if span < 30:
            raise ValueError("回测区间至少 30 天")
        need = min(2500, span + 260)
        kl, bench = await _gather(ds.get_kline(code, need), ds.get_kline("000300", need, is_index=True))
        cfg = {
            "strategy": req.strategy,
            "params": req.params,
            "start": start,
            "end": end,
            "capital": req.capital,
            "commission": req.commission,
            "transfer_fee": req.transfer_fee,
            "slippage_bp": req.slippage_bp,
        }
        result = bt.run_backtest(code, kl["name"], kl["bars"], bench["bars"], cfg)
        result["source"] = "sample" if kl["source"] == "sample" else "akshare"
        return result
    except ValueError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": f"回测失败：{e}"})


# ---------------------------------------------------------------- 选股
class ScreenReq(BaseModel):
    weights: dict = Field(default_factory=dict)
    filters: dict = Field(default_factory=dict)
    top_n: int = 20


@app.post("/api/screen")
async def screen(req: ScreenReq):
    try:
        market = await ds.get_market_list(12)
        res = screener.screen(market["rows"], req.weights, req.filters, req.top_n)
        res["updated"] = market["updated"]
        res["market_count"] = len(market["rows"])
        return res
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": f"选股失败：{e}"})


# ---------------------------------------------------------------- 新闻 / 公告
@app.get("/api/news")
async def news(
    limit: int = Query(40, ge=5, le=80),
    sentiment: str = "",
    event: str = "",
    code: str = "",
    refresh: int = 0,
):
    try:
        items = newslib.enrich(await ds.get_fast_news(limit, bool(refresh)))
        if code:
            c = ds.normalize_code(code)
            items = [i for i in items if c in (i.get("related_codes") or [])]
        if sentiment:
            items = [i for i in items if i["sentiment"] == sentiment]
        if event:
            items = [i for i in items if i["event"] == event]
        return {"items": items, "summary": newslib.summarize(items), "updated": ds.now_str()}
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.get("/api/announcements")
async def announcements(code: str = "", limit: int = Query(20, ge=3, le=50), refresh: int = 0):
    try:
        items = newslib.enrich(await ds.get_announcements(code or None, limit, bool(refresh)))
        return {"items": items, "updated": ds.now_str()}
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


# ---------------------------------------------------------------- 涨停追踪
@app.get("/api/limit-tracking/pool")
async def lt_pool(
    date: str = "",
    min_boards: int = 0,
    max_boards: int = 0,
    industry: str = "",
    refresh: int = 0,
):
    """指定交易日的涨停池（本地库优先，refresh=1 强制拉新）。"""
    try:
        d = await lt.get_zt_pool(date or None, force=bool(refresh))
        items = lt.filter_items(d["items"], min_boards or None, max_boards or None, industry or None)
        return {
            "date": d["date"],
            "items": items,
            "count": len(items),
            "total": len(d["items"]),
            "cached": d["cached"],
            "updated": d["updated"],
        }
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.get("/api/limit-tracking/track")
async def lt_track(
    date: str = "",
    days: int = Query(5, ge=1, le=20),
    min_boards: int = 0,
    max_boards: int = 0,
    industry: str = "",
    refresh: int = 0,
):
    """涨停池后续 N 日追踪指标（逐日涨跌幅 / 量比 / 累计收益 / 最大回撤）。"""
    try:
        d = await lt.track_pool(
            date or None, days, min_boards or None, max_boards or None, industry or None, force=bool(refresh)
        )
        return {
            "date": d["date"],
            "days": d["days"],
            "items": d["items"],
            "count": len(d["items"]),
            "stats": d["stats"],
            "updated": d["updated"],
        }
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.get("/api/limit-tracking/stats")
async def lt_stats(
    date: str = "",
    days: int = Query(5, ge=1, le=20),
    min_boards: int = 0,
    max_boards: int = 0,
    industry: str = "",
    refresh: int = 0,
):
    """按连板数 / 题材分组统计平均收益、胜率与回撤。"""
    try:
        d = await lt.track_pool(
            date or None, days, min_boards or None, max_boards or None, industry or None, force=bool(refresh)
        )
        return {"date": d["date"], "days": d["days"], **d["stats"], "updated": d["updated"]}
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})


# ---------------------------------------------------------------- 时间校准
class TimeReq(BaseModel):
    value: str


@app.get("/api/time/formats")
async def time_formats():
    return {"items": [{"label": a, "sample": b} for a, b in timecal.FORMATS]}


@app.post("/api/time/convert")
async def time_convert(req: TimeReq):
    try:
        return timecal.convert(req.value)
    except ValueError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})


# ---------------------------------------------------------------- 文档库
@app.get("/api/docs")
async def docs_list():
    items = doclib.list_docs()
    cats = {}
    for it in items:
        cats.setdefault(it["category"], 0)
        cats[it["category"]] += 1
    return {"items": items, "categories": cats, "total": len(items)}


@app.get("/api/docs/{idx}")
async def docs_detail(idx: int):
    doc = doclib.get_doc(idx)
    if not doc:
        return JSONResponse(status_code=404, content={"error": "文档不存在"})
    return doc


@app.get("/api/docs-search")
async def docs_search(q: str = ""):
    return {"items": doclib.search(q), "query": q}


@app.get("/api/status")
async def status():
    return ds.source_snapshot()


@app.get("/{full_path:path}")
async def spa_fallback(full_path: str):
    if full_path.startswith("api/"):
        return JSONResponse(status_code=404, content={"error": "not found"})
    return FileResponse(os.path.join(WEB_DIR, "index.html"))
