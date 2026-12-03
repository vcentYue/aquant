"""数据层：AKShare 数据源（新浪 / 腾讯 / 财联社 / 巨潮）+ 内存/文件缓存 + 离线示例数据兜底。"""
from __future__ import annotations

import asyncio
import json
import os
import random
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any

import akshare as ak

DATA_DIR = os.environ.get("DATA_DIR", "/data")
CACHE_DIR = os.path.join(DATA_DIR, "cache")


def _writable(path):
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".probe")
        with open(probe, "w") as f:
            f.write("1")
        os.remove(probe)
        return True
    except Exception:
        return False


if not _writable(CACHE_DIR):
    # 数据目录不可写时退到临时目录，保证缓存可用
    CACHE_DIR = os.path.join(tempfile.gettempdir(), "aquant-cache")
    os.makedirs(CACHE_DIR, exist_ok=True)

_cache: dict[str, tuple[float, Any]] = {}
STATUS: dict[str, dict] = {}

SNAP_TTL = 60
_snap: dict[str, Any] = {"ts": 0.0, "rows": [], "by_code": {}}
_snap_lock = asyncio.Lock()

_idx_spot: dict[str, Any] = {"ts": 0.0, "map": {}}
_ind_map: dict[str, Any] = {"ts": 0.0, "map": {}}
# 新浪 K 线接口内部用 mini-racer(V8) 解密，V8 实例不能并发创建，需串行化
_v8_lock = threading.Lock()
# 新闻/公告外部接口可能长时间不返回，用独立线程池隔离，避免拖慢其它取数
_news_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ak-news")
_ann_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ak-ann")


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _mark(key, ok):
    STATUS[key] = {"ok": ok, "time": now_str()}


def cache_get(key):
    item = _cache.get(key)
    if item and item[0] > time.time():
        return item[1]
    return None


def cache_set(key, value, ttl):
    _cache[key] = (time.time() + ttl, value)


def normalize_code(code: str) -> str:
    m = re.search(r"(\d{6})", str(code or ""))
    return m.group(1) if m else ""


# ------------------------------------------------------------ 代码 / 交易所前缀
INDEX_SINA = {
    "000001": "sh000001",
    "000300": "sh000300",
    "000688": "sh000688",
    "399001": "sz399001",
    "399006": "sz399006",
    "899050": "bj899050",
}


def _prefix(code: str) -> str:
    if code.startswith(("4", "8", "9")):
        return "bj"
    if code.startswith("6"):
        return "sh"
    return "sz"


def _sina_symbol(code: str, is_index: bool = False) -> str:
    code = normalize_code(code)
    if is_index:
        return INDEX_SINA.get(code, _prefix(code) + code)
    return _prefix(code) + code


def _f(v):
    """宽松转 float：'-' / '' / None -> None。"""
    if v in (None, "-", "", "nan"):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------ 示例股票池
SAMPLE_STOCKS = {
    "600000": ("浦发银行", "银行", 10.6, 293.5e9, 6.4, 0.45, 293.5e9),
    "600519": ("贵州茅台", "白酒", 1520.0, 1.256e9, 21.5, 7.8, 1.256e9),
    "000001": ("平安银行", "银行", 11.8, 19.4e9, 4.6, 0.55, 19.4e9),
    "000858": ("五粮液", "白酒", 130.0, 3.88e9, 15.2, 3.6, 3.88e9),
    "300750": ("宁德时代", "电池", 265.0, 4.39e9, 22.8, 4.9, 4.4e9),
    "002594": ("比亚迪", "汽车", 105.0, 11.6e9, 19.6, 3.9, 11.6e9),
    "601318": ("中国平安", "保险", 58.0, 18.2e9, 7.2, 1.1, 18.2e9),
    "600036": ("招商银行", "银行", 44.0, 20.6e9, 6.6, 1.0, 20.6e9),
    "000651": ("格力电器", "家电", 42.0, 5.6e9, 7.8, 1.9, 5.6e9),
    "601899": ("紫金矿业", "有色金属", 20.5, 26.3e9, 13.5, 3.2, 26.3e9),
    "300059": ("东方财富", "券商", 24.0, 15.8e9, 32.0, 4.3, 15.8e9),
    "688981": ("中芯国际", "半导体", 92.0, 7.9e9, 85.0, 4.6, 7.9e9),
    "600030": ("中信证券", "券商", 28.0, 14.8e9, 15.0, 1.5, 14.8e9),
    "002415": ("海康威视", "电子", 31.0, 9.2e9, 20.0, 3.2, 9.2e9),
    "600276": ("恒瑞医药", "医药", 55.0, 6.4e9, 48.0, 6.5, 6.4e9),
    "300760": ("迈瑞医疗", "医疗器械", 240.0, 1.21e9, 25.0, 7.2, 1.21e9),
    "601012": ("隆基绿能", "光伏", 18.0, 7.6e9, 28.0, 2.0, 7.6e9),
    "002475": ("立讯精密", "消费电子", 42.0, 7.2e9, 22.0, 4.0, 7.2e9),
    "600887": ("伊利股份", "食品", 29.0, 6.4e9, 17.5, 3.1, 6.4e9),
    "000333": ("美的集团", "家电", 72.0, 6.9e9, 14.0, 3.0, 6.9e9),
    "600900": ("长江电力", "电力", 30.0, 24.5e9, 20.0, 3.3, 24.5e9),
    "601166": ("兴业银行", "银行", 20.0, 20.8e9, 5.8, 0.6, 20.8e9),
}

INDEX_META = {
    "000001": ("上证指数", 3400.0, 0.10),
    "399001": ("深证成指", 10500.0, 0.12),
    "399006": ("创业板指", 2300.0, 0.15),
    "000300": ("沪深300", 4000.0, 0.10),
    "000688": ("科创50", 1250.0, 0.16),
    "899050": ("北证50", 820.0, 0.18),
}


def sample_name(code):
    meta = SAMPLE_STOCKS.get(normalize_code(code))
    if meta:
        return meta[0]
    return INDEX_META.get(normalize_code(code), ("未知标的", 0, 0))[0]


def _sample_bars(code, days=320):
    code = normalize_code(code)
    is_index = code in INDEX_META
    name, industry, base, float_shares, pe, pb, total_shares = SAMPLE_STOCKS.get(
        code, (sample_name(code), "综合", 20.0, 2e9, 20.0, 2.0, 2e9)
    )
    if is_index:
        iname, base, _ = INDEX_META[code]
        name, float_shares, pe, pb = iname, 0, None, None
    rnd = random.Random(int(code) * 7919 + 17)
    # 生成交易日序列（跳过周末）
    end = datetime.now()
    dates, d = [], end
    while len(dates) < days:
        if d.weekday() < 5:
            dates.append(d.strftime("%Y-%m-%d"))
        d -= timedelta(days=1)
    dates.reverse()

    price = base * rnd.uniform(0.72, 1.15)
    bars = []
    regime, regime_left = 0.0, 0
    vol_level = 0.018 if not is_index else 0.011
    for idx, dt in enumerate(dates):
        if regime_left <= 0:
            regime_left = rnd.randint(20, 55)
            regime = rnd.choice([-0.0016, -0.0006, 0.0, 0.0007, 0.0016, 0.0024])
        regime_left -= 1
        vol = vol_level * rnd.uniform(0.7, 1.6)
        ret = rnd.gauss(regime, vol)
        lim = 0.10 if not is_index else 0.10
        ret = max(-lim * 0.95, min(lim * 0.95, ret))
        pre_close = price
        price = max(0.5, price * (1 + ret))
        open_p = pre_close * (1 + rnd.gauss(0, vol * 0.4))
        high = max(open_p, price) * (1 + abs(rnd.gauss(0, vol * 0.45)))
        low = min(open_p, price) * (1 - abs(rnd.gauss(0, vol * 0.45)))
        base_vol = (float_shares * 0.0035 if float_shares else 2.3e8) / 100.0
        volume = base_vol * (0.55 + 2.2 * abs(ret) / max(vol, 1e-6)) * rnd.uniform(0.7, 1.4)
        volume = max(1000, volume)
        amount = volume * 100 * price
        turnover = volume * 100 / float_shares * 100 if float_shares else None
        bars.append(
            {
                "date": dt,
                "open": round(open_p, 2),
                "close": round(price, 2),
                "high": round(high, 2),
                "low": round(low, 2),
                "volume": round(volume, 0),
                "amount": round(amount, 2),
                "amplitude": round((high - low) / pre_close * 100, 2) if pre_close else 0,
                "pct": round((price / pre_close - 1) * 100, 2) if pre_close else 0,
                "change": round(price - pre_close, 2),
                "turnover": round(turnover, 2) if turnover is not None else None,
            }
        )
    return {
        "code": code,
        "name": name,
        "industry": industry,
        "source": "sample",
        "bars": bars,
    }


# ------------------------------------------------------------ 全市场快照（新浪 + 腾讯）
def _fetch_sina_spot():
    """新浪全市场快照：价格 / 开高低昨收 / 成交量额（股、元）。"""
    df = ak.stock_zh_a_spot_sina()
    out = {}
    for r in df.to_dict("records"):
        sym = str(r.get("代码") or "")
        code = sym[2:] if len(sym) > 2 else sym
        if not code:
            continue
        vol = _f(r.get("成交量"))
        out[code] = {
            "name": r.get("名称") or "",
            "price": _f(r.get("最新价")),
            "change": _f(r.get("涨跌额")),
            "pct": _f(r.get("涨跌幅")),
            "pre_close": _f(r.get("昨收")),
            "open": _f(r.get("今开")),
            "high": _f(r.get("最高")),
            "low": _f(r.get("最低")),
            "volume": round(vol / 100) if vol is not None else None,  # 股 -> 手
            "amount": _f(r.get("成交额")),
        }
    return out


def _fetch_tx_spot():
    """腾讯全市场快照：估值 / 市值 / 换手 / 量比 / 60日与年初表现 / 主力净流入。"""
    df = ak.stock_zh_a_spot_tx()
    out = {}
    for r in df.to_dict("records"):
        sym = str(r.get("code") or "")
        code = sym[2:] if len(sym) > 2 else sym
        if not code:
            continue
        amt_wan = _f(r.get("turnover"))  # 成交额（万元）
        out[code] = {
            "name": r.get("name") or "",
            "price": _f(r.get("zxj")),
            "change": _f(r.get("zd")),
            "pct": _f(r.get("zdf")),
            "volume": _f(r.get("volume")),  # 手
            "amount": round(amt_wan * 1e4, 2) if amt_wan is not None else None,
            "turnover": _f(r.get("hsl")),
            "volume_ratio": _f(r.get("lb")),
            "pe": _f(r.get("pe_ttm")),
            "pb": _f(r.get("pn")),
            "total_mcap": round(_f(r.get("zsz")) * 1e8, 2) if _f(r.get("zsz")) is not None else None,
            "float_mcap": round(_f(r.get("ltsz")) * 1e8, 2) if _f(r.get("ltsz")) is not None else None,
            "momentum_60d": _f(r.get("zdf_d60")),
            "ytd": _f(r.get("zdf_y")),
            "fund_flow": round(_f(r.get("zljlr")) * 1e4, 2) if _f(r.get("zljlr")) is not None else None,
        }
    return out


def _fetch_industry_map():
    """新浪行业板块 -> 个股行业映射，落盘缓存 24 小时。"""
    path = os.path.join(CACHE_DIR, "industry_map.json")
    try:
        if os.path.exists(path) and time.time() - os.path.getmtime(path) < 24 * 3600:
            with open(path) as f:
                data = json.load(f)
            if data:
                return data
    except Exception:
        pass
    spot = ak.stock_sector_spot(indicator="新浪行业")
    labels = [(str(r["label"]), str(r["板块"])) for r in spot.to_dict("records")]

    def one(item):
        label, name = item
        try:
            det = ak.stock_sector_detail(sector=label)
            return {str(c): name for c in det["code"].tolist()}
        except Exception:
            return {}

    mapping = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        for part in ex.map(one, labels):
            mapping.update(part)
    if mapping:
        try:
            with open(path, "w") as f:
                json.dump(mapping, f, ensure_ascii=False)
        except Exception:
            pass
    return mapping


async def _refresh_snapshot():
    sina, tx, ind = await asyncio.gather(
        asyncio.to_thread(_fetch_sina_spot),
        asyncio.to_thread(_fetch_tx_spot),
        asyncio.to_thread(_fetch_industry_map),
        return_exceptions=True,
    )
    sina = sina if isinstance(sina, dict) else {}
    tx = tx if isinstance(tx, dict) else {}
    ind = ind if isinstance(ind, dict) else {}
    if not sina and not tx:
        raise ValueError("spot snapshot empty")

    codes = set(tx) | set(sina)
    rows = []
    for code in codes:
        s = sina.get(code) or {}
        t = tx.get(code) or {}
        price = s.get("price") if s.get("price") is not None else t.get("price")
        pct = s.get("pct") if s.get("pct") is not None else t.get("pct")
        change = s.get("change") if s.get("change") is not None else t.get("change")
        rows.append(
            {
                "code": code,
                "name": re.sub(r"\s+", "", s.get("name") or t.get("name") or ""),
                "price": price,
                "change": change,
                "pct": pct,
                "open": s.get("open"),
                "high": s.get("high"),
                "low": s.get("low"),
                "pre_close": s.get("pre_close"),
                "volume": s.get("volume") if s.get("volume") is not None else t.get("volume"),
                "amount": s.get("amount") if s.get("amount") is not None else t.get("amount"),
                "turnover": t.get("turnover"),
                "volume_ratio": t.get("volume_ratio"),
                "pe": t.get("pe"),
                "pb": t.get("pb"),
                "total_mcap": t.get("total_mcap"),
                "float_mcap": t.get("float_mcap"),
                "momentum_60d": t.get("momentum_60d"),
                "ytd": t.get("ytd"),
                "fund_flow": t.get("fund_flow"),
                "industry": ind.get(code) or "其他",
            }
        )
    rows.sort(key=lambda x: x.get("amount") or 0, reverse=True)
    _snap["rows"] = rows
    _snap["by_code"] = {r["code"]: r for r in rows}
    _snap["ts"] = time.time()
    _ind_map["map"] = ind
    _ind_map["ts"] = time.time()


async def _ensure_snapshot(wait=True):
    if _snap["rows"] and time.time() - _snap["ts"] < SNAP_TTL:
        return _snap
    if _snap["rows"] and not wait:
        return _snap
    async with _snap_lock:
        if _snap["rows"] and time.time() - _snap["ts"] < SNAP_TTL:
            return _snap
        try:
            await _refresh_snapshot()
            _mark("snapshot", True)
        except Exception:
            _mark("snapshot", False)
            if not _snap["rows"]:
                raise
    return _snap


def _spot_name(code):
    return (_snap["by_code"].get(code) or {}).get("name") or ""


# ------------------------------------------------------------ K线
def _to_bars(records):
    bars = []
    prev_close = None
    for r in records:
        close = _f(r.get("close"))
        open_p = _f(r.get("open"))
        high = _f(r.get("high"))
        low = _f(r.get("low"))
        if close is None or open_p is None or high is None or low is None:
            continue
        volume = _f(r.get("volume"))
        amount = _f(r.get("amount"))
        turnover = _f(r.get("turnover"))
        outstanding = _f(r.get("outstanding_share"))
        pct = (close / prev_close - 1) * 100 if prev_close else 0.0
        change = close - prev_close if prev_close else 0.0
        amplitude = (high - low) / prev_close * 100 if prev_close else 0.0
        if turnover is not None:
            turnover = turnover * 100  # 新浪为比例，转百分比
        elif outstanding and volume:
            turnover = volume / outstanding * 100
        bars.append(
            {
                "date": str(r.get("date"))[:10],
                "open": round(open_p, 2),
                "close": round(close, 2),
                "high": round(high, 2),
                "low": round(low, 2),
                "volume": round(volume / 100) if volume is not None else None,  # 股 -> 手
                "amount": round(amount, 2) if amount is not None else None,
                "amplitude": round(amplitude, 2),
                "pct": round(pct, 2),
                "change": round(change, 2),
                "turnover": round(turnover, 2) if turnover is not None else None,
            }
        )
        prev_close = close
    return bars


def _resample(bars, period):
    """把日线聚合为周线 / 月线。"""
    if period == "daily" or not bars:
        return bars
    out, cur_key, acc = [], None, None
    for b in bars:
        dt = datetime.strptime(b["date"][:10], "%Y-%m-%d")
        key = dt.isocalendar()[:2] if period == "weekly" else (dt.year, dt.month)
        if key != cur_key:
            if acc:
                out.append(acc)
            cur_key, acc = key, dict(b)
        else:
            acc["high"] = max(acc["high"], b["high"])
            acc["low"] = min(acc["low"], b["low"])
            acc["close"] = b["close"]
            acc["date"] = b["date"]
            acc["volume"] = (acc["volume"] or 0) + (b["volume"] or 0)
            if b["amount"] is not None:
                acc["amount"] = (acc["amount"] or 0) + b["amount"]
    if acc:
        out.append(acc)
    # 重算涨跌幅等衍生字段
    prev_close = None
    for b in out:
        close = b["close"]
        b["pct"] = round((close / prev_close - 1) * 100, 2) if prev_close else 0.0
        b["change"] = round(close - prev_close, 2) if prev_close else 0.0
        b["amplitude"] = round((b["high"] - b["low"]) / prev_close * 100, 2) if prev_close else 0.0
        prev_close = close
    return out


def _fetch_kline(code, beg, end, period, is_index):
    sym = _sina_symbol(code, is_index)
    with _v8_lock:
        if is_index:
            df = ak.index_zh_daily_sina(symbol=sym)
        else:
            df = ak.stock_zh_a_hist_sina(
                symbol=sym, period=period, start_date=beg, end_date=end, adjust="qfq"
            )
    records = df.to_dict("records")
    if is_index:
        if beg:
            cutoff = f"{beg[:4]}-{beg[4:6]}-{beg[6:8]}"
            records = [r for r in records if str(r.get("date"))[:10] >= cutoff]
        return _resample(_to_bars(records), period)
    return _to_bars(records)


async def get_kline(code, days=320, period="daily", use_cache=True, is_index=False):
    code = normalize_code(code)
    if not code:
        raise ValueError("无效的股票代码")
    key = f"kline:{code}:{period}:{days}:{int(is_index)}"
    if use_cache:
        hit = cache_get(key)
        if hit:
            return hit
    file_path = os.path.join(CACHE_DIR, f"ak_kline_{code}_{period}_{days}_{int(is_index)}.json")
    if use_cache and os.path.exists(file_path):
        try:
            if time.time() - os.path.getmtime(file_path) < 6 * 3600:
                with open(file_path) as f:
                    val = json.load(f)
                cache_set(key, val, 1800)
                return val
        except Exception:
            pass

    span_days = days * (2 if period == "daily" else 8 if period == "weekly" else 32)
    beg = (datetime.now() - timedelta(days=span_days)).strftime("%Y%m%d")
    end = datetime.now().strftime("%Y%m%d")
    try:
        bars = await asyncio.to_thread(_fetch_kline, code, beg, end, period, is_index)
        if len(bars) < min(30, max(days, 5)):
            raise ValueError("empty kline")
        name = _spot_name(code)
        if not name and is_index:
            name = INDEX_META.get(code, ("",))[0]
        if not name and not is_index:
            name = SAMPLE_STOCKS.get(code, ("",))[0]
        val = {
            "code": code,
            "name": name,
            "source": "akshare",
            "bars": bars[-days:],
        }
        cache_set(key, val, 1800)
        _mark("kline", True)
        try:
            with open(file_path, "w") as f:
                json.dump(val, f)
        except Exception:
            pass
        return val
    except Exception:
        _mark("kline", False)
        val = _sample_bars(code, max(days, 320))
        val["bars"] = val["bars"][-days:]
        cache_set(key, val, 300)
        return val


# ------------------------------------------------------------ 实时行情
async def get_quote(code):
    code = normalize_code(code)
    key = f"quote:{code}"
    hit = cache_get(key)
    if hit:
        return hit
    try:
        snap = await _ensure_snapshot()
        row = snap["by_code"].get(code)
        if not row or row.get("price") is None:
            raise ValueError("empty quote")
        price = row.get("price")
        total_mcap, float_mcap = row.get("total_mcap"), row.get("float_mcap")
        q = {
            "code": code,
            "name": row.get("name") or sample_name(code),
            "price": price,
            "high": row.get("high"),
            "low": row.get("low"),
            "open": row.get("open"),
            "volume": row.get("volume"),
            "amount": row.get("amount"),
            "volume_ratio": row.get("volume_ratio"),
            "pre_close": row.get("pre_close"),
            "total_mcap": total_mcap,
            "float_mcap": float_mcap,
            "pe": row.get("pe"),
            "pb": row.get("pb"),
            "turnover": row.get("turnover"),
            "change": row.get("change"),
            "pct": row.get("pct"),
            "float_shares": (float_mcap / price) if float_mcap and price else None,
            "source": "akshare",
        }
        cache_set(key, q, 20)
        _mark("quote", True)
        return q
    except Exception:
        _mark("quote", False)
        bars = _sample_bars(code, 60)["bars"]
        last, prev = bars[-1], bars[-2]
        meta = SAMPLE_STOCKS.get(code)
        price = last["close"]
        q = {
            "code": code,
            "name": sample_name(code),
            "price": price,
            "high": last["high"],
            "low": last["low"],
            "open": last["open"],
            "volume": last["volume"],
            "amount": last["amount"],
            "volume_ratio": 1.0,
            "pre_close": prev["close"],
            "total_mcap": price * meta[6] if meta else None,
            "float_mcap": price * meta[3] if meta else None,
            "pe": meta[4] if meta else None,
            "pb": meta[5] if meta else None,
            "turnover": last["turnover"],
            "change": round(price - prev["close"], 2),
            "pct": round((price / prev["close"] - 1) * 100, 2),
            "float_shares": meta[3] if meta else None,
            "source": "sample",
        }
        cache_set(key, q, 60)
        return q


# ------------------------------------------------------------ 指数行情
def _fetch_index_spot():
    df = ak.index_zh_spot_sina()
    out = {}
    for r in df.to_dict("records"):
        sym = str(r.get("代码") or "")
        code = sym[2:]
        out[code] = {
            "name": r.get("名称") or "",
            "price": _f(r.get("最新价")),
            "change": _f(r.get("涨跌额")),
            "pct": _f(r.get("涨跌幅")),
            "pre_close": _f(r.get("昨收")),
            "open": _f(r.get("今开")),
            "high": _f(r.get("最高")),
            "low": _f(r.get("最低")),
            "volume": _f(r.get("成交量")),
            "amount": _f(r.get("成交额")),
        }
    return out


async def get_index_quotes():
    key = "indices"
    hit = cache_get(key)
    if hit:
        return hit
    try:
        if not _idx_spot["map"] or time.time() - _idx_spot["ts"] > 60:
            _idx_spot["map"] = await asyncio.to_thread(_fetch_index_spot)
            _idx_spot["ts"] = time.time()
        spot = _idx_spot["map"]
        out = []
        for code in INDEX_META:
            d = spot.get(code)
            if not d:
                # 新浪指数快照缺北证50等，用最近日线兜底
                kl = await get_kline(code, 60, is_index=True)
                bars = kl["bars"]
                last, prev = bars[-1], bars[-2]
                d = {
                    "name": INDEX_META[code][0],
                    "price": last["close"],
                    "change": round(last["close"] - prev["close"], 2),
                    "pct": round((last["close"] / prev["close"] - 1) * 100, 2),
                    "pre_close": prev["close"],
                    "open": last["open"],
                    "high": last["high"],
                    "low": last["low"],
                    "amount": last.get("amount"),
                }
            out.append({"code": code, "source": "akshare", **d})
        _mark("indices", True)
    except Exception:
        _mark("indices", False)
        out = []
        for code, (name, base, _) in INDEX_META.items():
            bars = _sample_bars(code, 10)["bars"]
            last, prev = bars[-1], bars[-2]
            out.append(
                {
                    "code": code,
                    "name": name,
                    "price": last["close"],
                    "high": last["high"],
                    "low": last["low"],
                    "open": last["open"],
                    "amount": last["amount"],
                    "pre_close": prev["close"],
                    "change": round(last["close"] - prev["close"], 2),
                    "pct": round((last["close"] / prev["close"] - 1) * 100, 2),
                    "source": "sample",
                }
            )
    cache_set(key, out, 30)
    return out


# ------------------------------------------------------------ 全市场快照接口
async def get_market_list(pages=12):
    key = f"market:{pages}"
    hit = cache_get(key)
    if hit:
        return hit
    try:
        snap = await _ensure_snapshot()
        rows = [r for r in snap["rows"] if r.get("code") and r.get("price")]
        if len(rows) < 50:
            raise ValueError("market list empty")
        _mark("market", True)
        val = {"source": "akshare", "updated": now_str(), "rows": rows}
    except Exception:
        _mark("market", False)
        rows = []
        for code, (name, industry, base, float_shares, pe, pb, total_shares) in SAMPLE_STOCKS.items():
            rnd = random.Random(int(code))
            pct = round(rnd.gauss(0, 3.2), 2)
            price = round(base * (1 + pct / 100), 2)
            turnover = round(rnd.uniform(0.4, 8.0), 2)
            rows.append(
                {
                    "code": code,
                    "name": name,
                    "price": price,
                    "pct": pct,
                    "volume": round(float_shares * turnover / 100),
                    "amount": round(price * float_shares * turnover / 100),
                    "turnover": turnover,
                    "pe": pe,
                    "pb": pb,
                    "total_mcap": price * total_shares,
                    "float_mcap": price * float_shares,
                    "momentum_60d": round(rnd.gauss(0, 18), 2),
                    "ytd": round(rnd.gauss(0, 30), 2),
                    "fund_flow": round(rnd.gauss(0, 6e7)),
                    "industry": industry,
                }
            )
        rows.sort(key=lambda x: x.get("amount") or 0, reverse=True)
        val = {"source": "sample", "updated": now_str(), "rows": rows}
    cache_set(key, val, 120)
    return val


# ------------------------------------------------------------ 行业热度
async def get_industries():
    key = "industries"
    hit = cache_get(key)
    if hit:
        return hit
    try:
        def load():
            df = ak.stock_sector_spot(indicator="新浪行业")
            out = []
            for r in df.to_dict("records"):
                amount = _f(r.get("总成交额")) or 0
                out.append(
                    {
                        "industry": str(r.get("板块") or "其他"),
                        "avg_pct": round(_f(r.get("涨跌幅")) or 0, 2),
                        "count": int(_f(r.get("公司家数")) or 0),
                        "amount_yi": round(amount / 1e8, 1),
                    }
                )
            return out

        val = await asyncio.to_thread(load)
        val.sort(key=lambda x: x["avg_pct"], reverse=True)
        cache_set(key, val, 600)
        _mark("industry", True)
        return val
    except Exception:
        _mark("industry", False)
        return []


# ------------------------------------------------------------ 涨跌分布
def _limit_ratio(code):
    # 创业板 / 科创板 20%，北交所 30%，其余 10%
    if code.startswith(("30", "68")):
        return 19.8
    if code.startswith(("4", "8", "9")):
        return 29.5
    return 9.85


async def get_breadth():
    key = "breadth"
    hit = cache_get(key)
    if hit:
        return hit
    try:
        snap = await _ensure_snapshot()
        up = down = flat = limit_up = limit_down = 0
        buckets: dict[int, int] = {}
        for r in snap["rows"]:
            pct = r.get("pct")
            if pct is None:
                continue
            up += pct > 0
            down += pct < 0
            flat += pct == 0
            lim = _limit_ratio(r["code"])
            if pct >= lim:
                limit_up += 1
            if pct <= -lim:
                limit_down += 1
            b = int(round(pct))
            b = max(-11, min(11, b))
            buckets[b] = buckets.get(b, 0) + 1
        if up + down + flat < 100:
            raise ValueError("breadth empty")
        val = {
            "source": "akshare",
            "date": datetime.now().strftime("%Y%m%d"),
            "up": up,
            "down": down,
            "flat": flat,
            "limit_up": limit_up,
            "limit_down": limit_down,
            "buckets": [{"bucket": k, "count": v} for k, v in sorted(buckets.items())],
        }
        _mark("breadth", True)
    except Exception:
        _mark("breadth", False)
        rnd = random.Random(int(datetime.now().strftime("%Y%m%d")))
        up = rnd.randint(1800, 3200)
        down = rnd.randint(1500, 3000)
        val = {
            "source": "sample",
            "date": datetime.now().strftime("%Y%m%d"),
            "up": up,
            "down": down,
            "flat": rnd.randint(80, 200),
            "limit_up": rnd.randint(20, 90),
            "limit_down": rnd.randint(0, 12),
            "buckets": [],
        }
    cache_set(key, val, 120)
    return val


# ------------------------------------------------------------ 新闻 / 公告
def _news_names():
    return {r["name"]: r["code"] for r in _snap["rows"] if r.get("name") and len(r["name"]) >= 3}


def _related_codes(text, names):
    codes = []
    for name, code in names.items():
        if name in text:
            codes.append(code)
            if len(codes) >= 3:
                break
    return codes


def _fetch_news():
    """东方财富源：200 条全球要闻 + 400 条财经早餐/专栏，每条带原文链接。"""
    items = []

    def push_em(df, title_key="标题", body_key="摘要", link_key="链接", time_key="发布时间"):
        for r in df.to_dict("records"):
            title = str(r.get(title_key) or "").strip()
            body = str(r.get(body_key) or "").strip()
            link = str(r.get(link_key) or "").strip()
            t = str(r.get(time_key) or "").strip()
            if not title and body:
                title = body[:40]
            if not title:
                continue
            # 去掉常见的【】包裹的小节标识在 summary 里
            m = re.match(r"【(.+?)】\s*(.*)", body, re.S)
            summary = (m.group(2) if m else body)
            items.append({"title": title, "summary": summary, "time": t, "url": link})

    # stock_news_global_em / stock_news_cjzc_em 都是 (标题, 摘要, 发布时间, 链接)
    try:
        push_em(ak.stock_news_global_em())
    except Exception:
        pass
    try:
        push_em(ak.stock_news_cjzc_em())
    except Exception:
        pass
    # stock_news_em 字段不同，补 10 条滚动快讯（带"新闻链接"）
    try:
        df = ak.stock_news_em(symbol="全部")
        for r in df.to_dict("records"):
            title = str(r.get("新闻标题") or "").strip()
            body = str(r.get("新闻内容") or "").strip()
            if not title and body:
                title = body[:40]
            if not title:
                continue
            items.append(
                {
                    "title": title,
                    "summary": body,
                    "time": str(r.get("发布时间") or "").strip(),
                    "url": str(r.get("新闻链接") or "").strip(),
                }
            )
    except Exception:
        pass

    names = _news_names()
    out = []
    seen = set()
    for it in items:
        key = re.sub(r"\s+", "", it["title"])[:40]
        if key in seen or not key:
            continue
        seen.add(key)
        text = it["title"] + it["summary"]
        out.append(
            {
                "id": f"ak-{abs(hash(it['title'])) % 10**12}",
                "title": it["title"],
                "summary": it["summary"][:360],
                "time": it["time"],
                "related_codes": _related_codes(text, names),
                "url": it["url"],
                "source": "eastmoney",
            }
        )
    # 东方财富的时间字段格式不统一，按倒序（新的在前）优先：
    # stock_news_global_em 的时间是精确到秒的 YYYY-MM-DD HH:MM:SS，可直接排序
    def sort_key(x):
        t = x.get("time") or ""
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", t)
        return int(m.group(1) + m.group(2) + m.group(3)) if m else 0

    out.sort(key=sort_key, reverse=True)
    return out


async def get_fast_news(limit=40, force=False):
    key = f"news:{limit}"
    prev = cache_get(key)
    if prev and not force:
        return prev
    try:
        loop = asyncio.get_running_loop()
        items = await asyncio.wait_for(loop.run_in_executor(_news_pool, _fetch_news), timeout=20)
        if not items:
            raise ValueError("no news")
        _mark("news", True)
        out = items[: max(10, limit)]
        cache_set(key, out, 120)
        return out
    except Exception:
        _mark("news", False)
        # 刷新超时/失败时保留上次数据，避免页面空白
        if prev:
            return prev
        out = sample_news()
        cache_set(key, out, 300)
        return out


SAMPLE_NEWS = [
    ("央行开展 5000 亿元 MLF 操作，中标利率维持不变", "央行公告称，为维护银行体系流动性合理充裕，今日开展中期借贷便利操作，利率保持稳定，市场解读为流动性延续宽松。", 2, "政策"),
    ("贵州茅台：前三季度净利润同比增长 12.6%，略超市场预期", "公司发布三季报，营收与净利润保持双位数增长，直销渠道占比继续提升。", 2, "业绩"),
    ("宁德时代与欧洲车企签订长期供货协议，金额超 200 亿元", "双方将在动力电池供应与回收体系上展开深度合作，协议期限五年。", 2, "订单"),
    ("某芯片龙头股东计划减持不超过 2% 股份", "公告显示，股东因自身资金需求拟通过集中竞价方式减持，减持期间为公告披露后十五个交易日。", -2, "减持"),
    ("比亚迪 10 月新能源车销量同比增长 28%，出口创新高", "公司产销快报显示海外市场延续高增，欧洲与东南亚贡献主要增量。", 2, "业绩"),
    ("证监会就程序化交易管理征求意见，强化高频交易监管", "新规拟对高频交易提出额外报告要求，并明确异常交易监控标准。", -1, "监管"),
    ("光伏组件价格企稳回升，行业库存降至年内低位", "机构调研显示，主流厂商排产环比改善，产业链盈利有望修复。", 1, "行业"),
    ("某医药公司创新药获批上市，适应症为晚期实体瘤", "该药物为国内首个同类靶点获批产品，预计明年开始贡献收入。", 2, "获批"),
    ("招商银行三季度净息差环比收窄，不良率保持稳定", "公司管理层在业绩说明会上表示，将继续优化资产负债结构。", 0, "业绩"),
    ("紫金矿业拟收购海外铜矿项目，对价约 12 亿美元", "项目达产后预计新增年产能 15 万吨铜精矿。", 1, "并购"),
    ("美联储官员释放鹰派信号，全球风险资产短线承压", "多位官员表示通胀回落速度不及预期，市场对降息预期降温。", -2, "海外"),
    ("某消费电子公司获得大客户新品订单，四季度产能满载", "供应链消息称，公司已进入备货高峰期。", 1, "订单"),
    ("上交所对某公司信息披露违规予以监管警示", "公司未及时披露重大合同进展，被采取监管措施。", -1, "监管"),
    ("多部门联合发布促进资本市场长期资金入市指导意见", "文件提出优化保险、年金等长期资金权益配置比例。", 2, "政策"),
]


def sample_news():
    now = datetime.now()
    out = []
    names = list(SAMPLE_STOCKS.items())
    for i, (title, summary, score, etype) in enumerate(SAMPLE_NEWS):
        t = (now - timedelta(minutes=17 * i + 6)).strftime("%Y-%m-%d %H:%M:%S")
        codes = []
        for code, (name, *_rest) in names:
            if name in title or name in summary:
                codes.append(code)
        out.append(
            {
                "id": f"sample-{i}",
                "title": title,
                "summary": summary,
                "time": t,
                "related_codes": codes,
                "url": "",
                "score": score,
                "event": etype,
                "source": "sample",
            }
        )
    return out


def _load_ann_all():
    path = os.path.join(CACHE_DIR, "ann_all_akshare.json")
    try:
        if os.path.exists(path) and time.time() - os.path.getmtime(path) < 3600:
            with open(path) as f:
                data = json.load(f)
            if data:
                return data
    except Exception:
        pass
    return None


def _fetch_announcements(code=None, limit=20):
    if code:
        end = datetime.now().strftime("%Y%m%d")
        beg = (datetime.now() - timedelta(days=120)).strftime("%Y%m%d")
        df = ak.stock_zh_a_disclosure_report_cninfo(
            symbol=code, start_date=beg, end_date=end
        )
        out = []
        for r in df.to_dict("records"):
            out.append(
                {
                    "id": f"ak-ann-{abs(hash(str(r.get('公告标题')) + str(r.get('公告时间')))) % 10**12}",
                    "title": str(r.get("公告标题") or ""),
                    "time": str(r.get("公告时间") or ""),
                    "codes": [str(r.get("代码") or code)],
                    "names": [str(r.get("简称") or "")],
                    "column": "",
                    "url": str(r.get("公告链接") or ""),
                    "source": "akshare",
                }
            )
            if len(out) >= limit:
                break
        return out
    cached = _load_ann_all()
    if cached:
        return cached[: max(10, min(limit, 60))]
    last_err = None
    for back in range(0, 8):
        day = (datetime.now() - timedelta(days=back)).strftime("%Y%m%d")
        try:
            df = ak.stock_notice_report(symbol="全部", date=day)
            records = df.to_dict("records")
            if not records:
                continue
            out = []
            for r in records[:60]:
                out.append(
                    {
                        "id": f"ak-ann-{abs(hash(str(r.get('公告标题')) + str(r.get('公告日期')))) % 10**12}",
                        "title": str(r.get("公告标题") or ""),
                        "time": str(r.get("公告日期") or ""),
                        "codes": [str(r.get("代码") or "")],
                        "names": [str(r.get("名称") or "")],
                        "column": str(r.get("公告类型") or ""),
                        "url": str(r.get("网址") or ""),
                        "source": "akshare",
                    }
                )
            try:
                with open(os.path.join(CACHE_DIR, "ann_all_akshare.json"), "w") as f:
                    json.dump(out, f, ensure_ascii=False)
            except Exception:
                pass
            return out[: max(10, min(limit, 60))]
        except Exception as e:
            last_err = e
    if last_err:
        raise last_err
    return []


async def get_announcements(code=None, limit=20, force=False):
    key = f"ann:{code or 'all'}:{limit}"
    prev = cache_get(key)
    if prev and not force:
        return prev
    try:
        loop = asyncio.get_running_loop()
        out = await asyncio.wait_for(
            loop.run_in_executor(_ann_pool, _fetch_announcements, normalize_code(code) or None, limit),
            timeout=10,
        )
        if not out:
            raise ValueError("no ann")
        out = out[: max(3, limit)]
        _mark("ann", True)
        cache_set(key, out, 600)
        return out
    except Exception:
        _mark("ann", False)
        # 刷新超时/失败时保留上次数据
        if prev:
            return prev
        out = sample_announcements(code, limit)
        cache_set(key, out, 300)
        return out


def sample_announcements(code=None, limit=20):
    now = datetime.now()
    titles = [
        ("关于控股股东部分股份解除质押的公告", "股权质押"),
        ("2026年第三季度报告", "定期报告"),
        ("关于回购公司股份的进展公告", "股份回购"),
        ("关于对外投资设立控股子公司的公告", "对外投资"),
        ("关于董事、高级管理人员减持计划预披露的公告", "股东减持"),
        ("关于签订重大合同的公告", "重大合同"),
        ("关于召开2026年第二次临时股东大会的通知", "股东大会"),
        ("关于获得政府补助的公告", "政府补助"),
        ("关于收购子公司少数股权的公告", "收购重组"),
        ("关于股票交易异常波动的公告", "交易提示"),
        ("关于变更会计师事务所的公告", "中介机构"),
        ("关于使用闲置募集资金进行现金管理的公告", "募集资金"),
    ]
    names = list(SAMPLE_STOCKS.items())
    out = []
    for i in range(min(limit, len(titles))):
        code_i, meta = names[i % len(names)]
        if code:
            code_i, meta = normalize_code(code), SAMPLE_STOCKS.get(normalize_code(code), (sample_name(code),))
        title = (meta[0] + ":" if meta else "") + titles[i][0]
        out.append(
            {
                "id": f"sample-ann-{i}",
                "title": title,
                "time": (now - timedelta(hours=7 * i + 2)).strftime("%Y-%m-%d %H:%M:%S"),
                "codes": [code_i],
                "names": [meta[0] if meta else ""],
                "column": titles[i][1],
                "url": "",
                "source": "sample",
            }
        )
    return out


# ------------------------------------------------------------ 搜索
async def suggest(keyword):
    keyword = (keyword or "").strip()
    if not keyword:
        return []
    try:
        snap = await _ensure_snapshot(wait=False)
        if not snap["rows"]:
            raise ValueError("snapshot empty")
        kw = keyword.lower()
        out = []
        for code, row in snap["by_code"].items():
            name = row.get("name") or ""
            if kw in code or kw in name.lower():
                out.append({"code": code, "name": name, "type": "A股"})
                if len(out) >= 6:
                    break
        for code, meta in INDEX_META.items():
            if len(out) >= 8:
                break
            if kw in code or kw in meta[0].lower():
                out.append({"code": code, "name": meta[0], "type": "指数"})
        return out
    except Exception:
        kw = keyword.lower()
        out = []
        for code, meta in SAMPLE_STOCKS.items():
            if kw in code or kw in meta[0].lower():
                out.append({"code": code, "name": meta[0], "type": "A股"})
        for code, meta in INDEX_META.items():
            if kw in code or kw in meta[0].lower():
                out.append({"code": code, "name": meta[0], "type": "指数"})
        return out[:8]


def source_snapshot():
    return {
        "status": STATUS,
        "now": now_str(),
        "data_dir": CACHE_DIR,
        "checked": bool(STATUS),
        "online": any(v.get("ok") for v in STATUS.values()) if STATUS else True,
    }


async def warm_up():
    """启动时预热快照 / 全市场公告，避免首次访问等待。"""
    try:
        await _ensure_snapshot()
    except Exception:
        pass
    try:
        await get_announcements(None, 40)
    except Exception:
        pass
