"""涨停追踪数据层：涨停池抓取 + 后续 N 日追踪 + 分组统计 + SQLite 缓存 + 盘后更新入口。

数据来源（AKShare）：
- 涨停池：ak.stock_zt_pool_em(date=YYYYMMDD)
- 日线：ak.stock_zh_a_hist_em（前复权，失败时回退新浪日线）

缓存策略：
- 涨停池按交易日整表落库（zt_pool），同一天不重复请求；
- 追踪结果按 (交易日, 代码, 天数) 落库（zt_track），窗口未走满时 6 小时内复用。

定时任务入口：
    python -m server.limit_tracking --days 5
    （也可由外部 cron / 调度器调用 update_daily()，建议每日收盘后执行）
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sqlite3
import tempfile
from datetime import datetime, timedelta

import akshare as ak

from . import datasource as ds

# ---------------------------------------------------------------- 数据库
def _db_file() -> str:
    primary = os.environ.get("LIMIT_TRACKING_DB") or os.path.join(ds.DATA_DIR, "limit_tracking.db")
    try:
        os.makedirs(os.path.dirname(primary), exist_ok=True)
        probe = primary + ".probe"
        with open(probe, "w") as f:
            f.write("1")
        os.remove(probe)
        return primary
    except Exception:
        return os.path.join(tempfile.gettempdir(), "aquant-limit-tracking.db")


DB_PATH = _db_file()

SCHEMA = """
CREATE TABLE IF NOT EXISTS zt_pool (
    trade_date TEXT NOT NULL,
    code       TEXT NOT NULL,
    name       TEXT,
    pct        REAL,
    price      REAL,
    amount     REAL,
    float_mcap REAL,
    total_mcap REAL,
    turnover   REAL,
    seal_amount REAL,
    first_time TEXT,
    last_time  TEXT,
    open_times INTEGER,
    stat       TEXT,
    boards     INTEGER,
    industry   TEXT,
    updated    TEXT,
    PRIMARY KEY (trade_date, code)
);
CREATE TABLE IF NOT EXISTS zt_track (
    trade_date TEXT NOT NULL,
    code       TEXT NOT NULL,
    days       INTEGER NOT NULL,
    cum_return REAL,
    max_drawdown REAL,
    win        INTEGER,
    daily      TEXT,
    updated    TEXT,
    PRIMARY KEY (trade_date, code, days)
);
CREATE TABLE IF NOT EXISTS zt_meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""

def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init_db():
    with _conn() as c:
        c.executescript(SCHEMA)


init_db()


# ---------------------------------------------------------------- 工具
def _norm_date(value) -> str:
    s = re.sub(r"\D", "", str(value or ""))
    return s[:8] if len(s) >= 8 else ""


def _f(v):
    try:
        if v is None or v == "-" or str(v) == "nan":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _set_meta(key, value):
    with _conn() as c:
        c.execute("REPLACE INTO zt_meta(key, value) VALUES(?, ?)", (key, value))


def _get_meta(key, default=""):
    with _conn() as c:
        row = c.execute("SELECT value FROM zt_meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def _latest_pool_date() -> str:
    with _conn() as c:
        row = c.execute("SELECT key FROM zt_meta WHERE key LIKE 'pool:%' ORDER BY key DESC LIMIT 1").fetchone()
    return row["key"][5:] if row else ""


# ---------------------------------------------------------------- 涨停池
def _fetch_pool(date: str) -> list[dict]:
    df = ak.stock_zt_pool_em(date=date)
    if df is None or len(df) == 0:
        return []
    out = []
    for r in df.to_dict("records"):
        out.append(
            {
                "code": str(r.get("代码") or "").zfill(6),
                "name": str(r.get("名称") or ""),
                "pct": _f(r.get("涨跌幅")),
                "price": _f(r.get("最新价")),
                "amount": _f(r.get("成交额")),
                "float_mcap": _f(r.get("流通市值")),
                "total_mcap": _f(r.get("总市值")),
                "turnover": _f(r.get("换手率")),
                "seal_amount": _f(r.get("封板资金")),
                "first_time": str(r.get("首次封板时间") or ""),
                "last_time": str(r.get("最后封板时间") or ""),
                "open_times": int(_f(r.get("炸板次数")) or 0),
                "stat": str(r.get("涨停统计") or ""),
                "boards": int(_f(r.get("连板数")) or 1),
                "industry": str(r.get("所属行业") or ""),
            }
        )
    return out


def _save_pool(date: str, rows: list[dict]):
    now = ds.now_str()
    with _conn() as c:
        # 同一天的旧数据整体替换，避免上游修正后残留多余记录
        c.execute("DELETE FROM zt_pool WHERE trade_date=?", (date,))
        c.executemany(
            """REPLACE INTO zt_pool(trade_date, code, name, pct, price, amount, float_mcap, total_mcap,
                   turnover, seal_amount, first_time, last_time, open_times, stat, boards, industry, updated)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    date, r["code"], r["name"], r["pct"], r["price"], r["amount"], r["float_mcap"],
                    r["total_mcap"], r["turnover"], r["seal_amount"], r["first_time"], r["last_time"],
                    r["open_times"], r["stat"], r["boards"], r["industry"], now,
                )
                for r in rows
            ],
        )
    _set_meta(f"pool:{date}", now)


def _load_pool(date: str) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM zt_pool WHERE trade_date=? ORDER BY boards DESC, amount DESC", (date,)
        ).fetchall()
    return [{k: r[k] for k in r.keys() if k not in ("trade_date", "updated")} for r in rows]


def _latest_trade_date() -> str:
    """从今天往回找最近一个有涨停数据的交易日。"""
    d = datetime.now()
    for _ in range(15):
        if d.weekday() < 5:
            s = d.strftime("%Y%m%d")
            try:
                if _load_pool(s) or _fetch_pool(s):
                    return s
            except Exception:
                pass
        d -= timedelta(days=1)
    return datetime.now().strftime("%Y%m%d")


def _prev_pool_date(before: str) -> str:
    """库中早于 before 的最近交易日。"""
    with _conn() as c:
        row = c.execute("SELECT MAX(trade_date) FROM zt_pool WHERE trade_date < ?", (before,)).fetchone()
    return row[0] or "" if row else ""


def _prev_trade_date(before: str) -> str:
    """从 before 前一天往回找最近的交易日（优先用库里已有的涨停数据）。"""
    d = datetime.strptime(before, "%Y%m%d") - timedelta(days=1)
    for _ in range(10):
        if d.weekday() < 5:
            s = d.strftime("%Y%m%d")
            try:
                if _load_pool(s) or _fetch_pool(s):
                    return s
            except Exception:
                pass
        d -= timedelta(days=1)
    return ""


async def get_zt_pool(date: str | None = None, force: bool = False) -> dict:
    """获取指定交易日涨停池；不传日期时取最近一个有数据的交易日。"""
    d = _norm_date(date)
    if not d:
        d = _latest_pool_date()
        if d and not force:
            rows = _load_pool(d)
            if rows:
                return {"date": d, "items": rows, "cached": True, "updated": _get_meta(f"pool:{d}")}
        d = await asyncio.to_thread(_latest_trade_date)

    if not force:
        rows = _load_pool(d)
        if rows:
            return {"date": d, "items": rows, "cached": True, "updated": _get_meta(f"pool:{d}")}

    rows = await asyncio.to_thread(_fetch_pool, d)
    if rows:
        _save_pool(d, rows)
    return {"date": d, "items": rows, "cached": False, "updated": ds.now_str()}


def filter_items(items, min_boards=None, max_boards=None, industry=None):
    out = items
    if min_boards:
        out = [i for i in out if (i.get("boards") or 0) >= int(min_boards)]
    if max_boards:
        out = [i for i in out if (i.get("boards") or 0) <= int(max_boards)]
    if industry:
        key = str(industry).strip()
        out = [i for i in out if key in (i.get("industry") or "")]
    return out


# ---------------------------------------------------------------- 日线
def _em_hist(code: str, beg: str, end: str) -> list[dict]:
    df = ak.stock_zh_a_hist_em(symbol=code, period="daily", start_date=beg, end_date=end, adjust="qfq")
    if df is None or len(df) == 0:
        return []
    bars = []
    for r in df.to_dict("records"):
        bars.append(
            {
                "date": str(r.get("日期") or "")[:10],
                "open": _f(r.get("开盘")),
                "close": _f(r.get("收盘")),
                "high": _f(r.get("最高")),
                "low": _f(r.get("最低")),
                "volume": _f(r.get("成交量")),
                "amount": _f(r.get("成交额")),
                "pct": _f(r.get("涨跌幅")),
                "turnover": _f(r.get("换手率")),
            }
        )
    return bars


def _sina_hist(code: str, beg: str, end: str) -> list[dict]:
    bars = ds._fetch_kline(code, beg, end, "daily", False)
    out = []
    for b in bars:
        out.append(
            {
                "date": str(b.get("date") or "")[:10],
                "open": b.get("open"),
                "close": b.get("close"),
                "high": b.get("high"),
                "low": b.get("low"),
                "volume": b.get("volume"),
                "amount": b.get("amount"),
                "pct": b.get("pct"),
                "turnover": b.get("turnover"),
            }
        )
    return out


async def _hist(code: str, beg: str, end: str) -> list[dict]:
    key = f"lt-hist:{code}:{beg}:{end}"
    hit = ds.cache_get(key)
    if hit is not None:
        return hit
    try:
        bars = await asyncio.to_thread(_em_hist, code, beg, end)
    except Exception:
        bars = []
    if not bars:
        try:
            bars = await asyncio.to_thread(_sina_hist, code, beg, end)
        except Exception:
            bars = []
    ds.cache_set(key, bars, 6 * 3600)
    return bars


# ---------------------------------------------------------------- 追踪计算
def _calc_track(bars: list[dict], date: str, days: int) -> dict | None:
    if not bars:
        return None
    target = f"{date[:4]}-{date[4:6]}-{date[6:8]}"
    idx = None
    for i, b in enumerate(bars):
        if b["date"] <= target:
            idx = i
        else:
            break
    if idx is None:
        return None
    entry = bars[idx]["close"]
    if not entry:
        return None

    daily, max_dd = [], 0.0
    for k in range(idx + 1, min(idx + 1 + days, len(bars))):
        b = bars[k]
        prev = bars[k - 1]["close"]
        pct = (b["close"] / prev - 1) * 100 if prev else None
        vols = [x["volume"] for x in bars[max(0, k - 5) : k] if x.get("volume")]
        avg_vol = sum(vols) / len(vols) if vols else 0
        vr = (b["volume"] / avg_vol) if (avg_vol and b.get("volume")) else None
        cum = (b["close"] / entry - 1) * 100
        max_dd = min(max_dd, cum)
        daily.append(
            {
                "date": b["date"],
                "pct": round(pct, 2) if pct is not None else None,
                "volume_ratio": round(vr, 2) if vr is not None else None,
                "cum_return": round(cum, 2),
                "close": b["close"],
            }
        )
    cum_return = daily[-1]["cum_return"] if daily else None
    return {
        "days_tracked": len(daily),
        "entry_close": entry,
        "daily": daily,
        "cum_return": cum_return,
        "max_drawdown": round(max_dd, 2),
        "win": (cum_return or 0) > 0,
    }


def _save_track(date: str, code: str, days: int, track: dict):
    with _conn() as c:
        c.execute(
            "REPLACE INTO zt_track(trade_date, code, days, cum_return, max_drawdown, win, daily, updated)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (
                date, code, days, track.get("cum_return"), track.get("max_drawdown"),
                int(bool(track.get("win"))), json.dumps(track, ensure_ascii=False), ds.now_str(),
            ),
        )


def _load_track(date: str, days: int) -> dict[str, dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT code, cum_return, max_drawdown, win, daily, updated FROM zt_track WHERE trade_date=? AND days=?",
            (date, days),
        ).fetchall()
    now = datetime.now()
    out = {}
    for r in rows:
        try:
            track = json.loads(r["daily"]) if r["daily"] else {}
        except Exception:
            continue
        track.setdefault("days_tracked", len(track.get("daily") or []))
        track.setdefault("cum_return", r["cum_return"])
        track.setdefault("max_drawdown", r["max_drawdown"])
        track.setdefault("win", bool(r["win"]))
        fresh = False
        try:
            fresh = (now - datetime.strptime(r["updated"], "%Y-%m-%d %H:%M:%S")).total_seconds() < 6 * 3600
        except Exception:
            pass
        # 窗口未走满且缓存较旧时重新计算
        if track["days_tracked"] >= days or fresh:
            out[r["code"]] = track
    return out


async def track_pool(
    date: str | None = None,
    days: int = 5,
    min_boards: int | None = None,
    max_boards: int | None = None,
    industry: str | None = None,
    force: bool = False,
) -> dict:
    days = max(1, min(int(days or 5), 20))
    pool = await get_zt_pool(date, force=force)
    # 不指定日期且落在当天时，当天还没有 T+1 行情，自动退到上一个交易日
    if not _norm_date(date) and pool["date"] == datetime.now().strftime("%Y%m%d"):
        prev = _prev_pool_date(pool["date"]) or await asyncio.to_thread(_prev_trade_date, pool["date"])
        if prev:
            pool = await get_zt_pool(prev, force=force)
    d = pool["date"]
    rows = filter_items(pool["items"], min_boards, max_boards, industry)

    cached = {} if force else _load_track(d, days)
    base = datetime.strptime(d, "%Y%m%d")
    beg = (base - timedelta(days=12)).strftime("%Y%m%d")
    end = (base + timedelta(days=days * 2 + 10)).strftime("%Y%m%d")
    sem = asyncio.Semaphore(8)

    async def one(row):
        async with sem:
            bars = await _hist(row["code"], beg, end)
            track = _calc_track(bars, d, days)
            if track:
                _save_track(d, row["code"], days, track)
            return row["code"], track

    todo = [r for r in rows if r["code"] not in cached]
    if todo:
        for code, track in await asyncio.gather(*(one(r) for r in todo)):
            if track:
                cached[code] = track

    items = [{**r, "track": cached.get(r["code"])} for r in rows]
    return {
        "date": d,
        "days": days,
        "items": items,
        "stats": group_stats(items),
        "pool_cached": pool["cached"],
        "updated": ds.now_str(),
    }


# ---------------------------------------------------------------- 分组统计
def _board_bucket(n):
    n = int(n or 1)
    return f"{n}板" if n < 4 else "4板及以上"


def group_stats(items: list[dict]) -> dict:
    valid = [i for i in items if i.get("track") and i["track"].get("cum_return") is not None]
    if not valid:
        return {"summary": {"count": 0}, "by_boards": [], "by_theme": []}

    def agg(group):
        rets = [g["track"]["cum_return"] for g in group]
        dds = [g["track"]["max_drawdown"] for g in group if g["track"].get("max_drawdown") is not None]
        first = [g["track"]["daily"][0]["pct"] for g in group if g["track"]["daily"] and g["track"]["daily"][0]["pct"] is not None]
        return {
            "count": len(group),
            "avg_return": round(sum(rets) / len(rets), 2),
            "win_rate": round(sum(1 for g in group if g["track"].get("win")) / len(group) * 100, 1),
            "avg_max_drawdown": round(sum(dds) / len(dds), 2) if dds else None,
            "avg_next_day": round(sum(first) / len(first), 2) if first else None,
        }

    boards = {}
    themes = {}
    for it in valid:
        boards.setdefault(_board_bucket(it.get("boards")), []).append(it)
        themes.setdefault(it.get("industry") or "未分类", []).append(it)

    def order(key):
        m = re.match(r"(\d+)", key)
        return int(m.group(1)) if m else 99

    by_boards = [{"group": k, **agg(v)} for k, v in sorted(boards.items(), key=lambda kv: order(kv[0]))]
    by_theme = sorted(
        [{"group": k, **agg(v)} for k, v in themes.items()], key=lambda x: x["avg_return"], reverse=True
    )
    return {
        "summary": {"count": len(valid), **{k: v for k, v in agg(valid).items() if k != "count"}},
        "by_boards": by_boards,
        "by_theme": by_theme,
    }


# ---------------------------------------------------------------- 定时任务入口
async def update_daily(date: str | None = None, days: int = 5) -> dict:
    """每日盘后批量更新：强制刷新涨停池并重算追踪指标。"""
    days = max(1, min(int(days or 5), 20))
    pool = await get_zt_pool(date, force=True)
    if not pool["items"]:
        return {"ok": False, "date": pool["date"], "error": "该交易日无涨停数据（非交易日或接口无返回）"}
    res = await track_pool(pool["date"], days=days, force=True)
    return {
        "ok": True,
        "date": res["date"],
        "days": days,
        "stocks": len(res["items"]),
        "tracked": sum(1 for i in res["items"] if i.get("track")),
        "updated": res["updated"],
    }


def main():
    parser = argparse.ArgumentParser(description="涨停追踪 · 每日盘后批量更新")
    parser.add_argument("--date", default="", help="交易日 YYYYMMDD，默认最近交易日")
    parser.add_argument("--days", type=int, default=5, help="追踪天数，1-20")
    args = parser.parse_args()
    result = asyncio.run(update_daily(args.date or None, args.days))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
