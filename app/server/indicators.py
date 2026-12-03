"""技术指标计算引擎。

公式与信号规则依据社区 Skill 文档：
配套8 KDJ、配套9 MACD、配套10 成交量、配套11 换手率、配套12 WR、
配套13 EXPMA、配套14 ARBR、配套15 DPO、配套16 VR。
"""
from __future__ import annotations

import math
from statistics import pstdev, stdev


# ---------------------------------------------------------------- 基础工具
def _r(v, nd=4):
    if v is None:
        return None
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    return round(v, nd)


def sma(vals, n):
    out, q, s = [None] * len(vals), [], 0.0
    for i, v in enumerate(vals):
        q.append(v)
        s += v
        if len(q) > n:
            s -= q.pop(0)
        if len(q) == n:
            out[i] = s / n
    return out


def ema(vals, n):
    out, k = [], 2.0 / (n + 1)
    prev = None
    for v in vals:
        prev = v if prev is None else prev + k * (v - prev)
        out.append(prev)
    return out


def rolling_std(vals, n):
    out = [None] * len(vals)
    for i in range(n - 1, len(vals)):
        out[i] = stdev(vals[i - n + 1 : i + 1])
    return out


def highest(vals, n):
    out = [None] * len(vals)
    for i in range(len(vals)):
        seg = vals[max(0, i - n + 1) : i + 1]
        out[i] = max(seg)
    return out


def lowest(vals, n):
    out = [None] * len(vals)
    for i in range(len(vals)):
        seg = vals[max(0, i - n + 1) : i + 1]
        out[i] = min(seg)
    return out


def rolling_sum(vals, n, min_periods=1):
    out = [None] * len(vals)
    for i in range(len(vals)):
        seg = [v for v in vals[max(0, i - n + 1) : i + 1] if v is not None]
        if len(seg) >= min_periods:
            out[i] = sum(seg)
    return out


# ---------------------------------------------------------------- 指标
def kdj(bars, n=9, m1=3, m2=3):
    close = [b["close"] for b in bars]
    high = [b["high"] for b in bars]
    low = [b["low"] for b in bars]
    hh, ll = highest(high, n), lowest(low, n)
    rsv = []
    for c, h, l in zip(close, hh, ll):
        rsv.append(50.0 if h == l else (c - l) / (h - l) * 100)
    k_vals, d_vals = [50.0], [50.0]
    for i in range(1, len(rsv)):
        k_vals.append((m1 - 1) / m1 * k_vals[-1] + rsv[i] / m1)
        d_vals.append((m2 - 1) / m2 * d_vals[-1] + k_vals[i] / m2)
    j_vals = [3 * k - 2 * d for k, d in zip(k_vals, d_vals)]
    return {"K": k_vals, "D": d_vals, "J": j_vals}


def macd(bars, fast=12, slow=26, signal=9):
    close = [b["close"] for b in bars]
    ef, es = ema(close, fast), ema(close, slow)
    dif = [a - b for a, b in zip(ef, es)]
    dea = ema(dif, signal)
    hist = [2 * (a - b) for a, b in zip(dif, dea)]
    return {"DIF": dif, "DEA": dea, "MACD": hist}


def wr(bars, period=14):
    high = [b["high"] for b in bars]
    low = [b["low"] for b in bars]
    close = [b["close"] for b in bars]
    hh, ll = highest(high, period), lowest(low, period)
    out = [None] * len(bars)
    for i, (c, h, l) in enumerate(zip(close, hh, ll)):
        if h is not None and l is not None:
            out[i] = 50.0 if h == l else (h - c) / (h - l) * 100
    return {"WR": out}


def expma(bars, fast=12, slow=50):
    close = [b["close"] for b in bars]
    return {"EXPMA_FAST": ema(close, fast), "EXPMA_SLOW": ema(close, slow)}


def arbr(bars, n=26):
    ar, br = [None] * len(bars), [None] * len(bars)
    up, down, buy, sell = [], [], [], []
    prev_close = None
    for b in bars:
        up.append(b["high"] - b["open"])
        down.append(b["open"] - b["low"])
        if prev_close is None:
            buy.append(0.0)
            sell.append(0.0)
        else:
            buy.append(max(0.0, b["high"] - prev_close))
            sell.append(max(0.0, prev_close - b["low"]))
        prev_close = b["close"]
    for i in range(n - 1, len(bars)):
        us, ds = sum(up[i - n + 1 : i + 1]), sum(down[i - n + 1 : i + 1])
        bs, ss = sum(buy[i - n + 1 : i + 1]), sum(sell[i - n + 1 : i + 1])
        ar[i] = 100.0 if ds == 0 else us / ds * 100
        br[i] = 100.0 if ss == 0 else bs / ss * 100
    return {"AR": ar, "BR": br}


def dpo(bars, n=20, m=5):
    close = [b["close"] for b in bars]
    shift = n // 2 + 1
    sma_vals = sma(close, shift)
    dpo_vals = [None] * len(close)
    for i in range(len(close)):
        j = i - shift
        if j >= 0 and sma_vals[j] is not None:
            dpo_vals[i] = close[i] - sma_vals[j]
    madpo = sma([v if v is not None else 0.0 for v in dpo_vals], m)
    for i, v in enumerate(dpo_vals):
        if v is None:
            madpo[i] = None
    return {"DPO": dpo_vals, "MADPO": madpo}


def vr(bars, n=26, ma_period=10):
    vrs, th, tl, tq = [], [], [], []
    prev = None
    for b in bars:
        if prev is None:
            th.append(0.0)
            tl.append(0.0)
            tq.append(0.0)
        elif b["close"] > prev:
            th.append(b["volume"])
            tl.append(0.0)
            tq.append(0.0)
        elif b["close"] < prev:
            th.append(0.0)
            tl.append(b["volume"])
            tq.append(0.0)
        else:
            th.append(0.0)
            tl.append(0.0)
            tq.append(b["volume"])
        prev = b["close"]
    for i in range(len(bars)):
        s = slice(max(0, i - n + 1), i + 1)
        TH, TL, TQ = sum(th[s]), sum(tl[s]), sum(tq[s])
        den = TL * 2 + TQ
        vrs.append(100.0 if den == 0 else 100 * (TH * 2 + TQ) / den)
    return {"VR": vrs, "VRMA": sma(vrs, ma_period)}


def volume_set(bars):
    vol = [b["volume"] for b in bars]
    out = {f"VMA{w}": sma(vol, w) for w in (5, 10, 20, 60)}
    ratio = [None] * len(vol)
    for i in range(5, len(vol)):
        base = sum(vol[i - 5 : i]) / 5
        ratio[i] = vol[i] / base if base else None
    out["VRATIO"] = ratio
    # OBV
    obv, cur = [], 0.0
    prev = None
    for b in bars:
        if prev is not None:
            if b["close"] > prev:
                cur += b["volume"]
            elif b["close"] < prev:
                cur -= b["volume"]
        obv.append(cur)
        prev = b["close"]
    out["OBV"] = obv
    # MFI(14)
    tp = [(b["high"] + b["low"] + b["close"]) / 3 for b in bars]
    mf = [t * b["volume"] for t, b in zip(tp, bars)]
    mfi = [None] * len(bars)
    for i in range(14, len(bars)):
        pos = sum(mf[j] for j in range(i - 13, i + 1) if tp[j] > tp[j - 1])
        neg = sum(mf[j] for j in range(i - 13, i + 1) if tp[j] < tp[j - 1])
        mfi[i] = 100.0 if neg == 0 else 100 - 100 / (1 + pos / neg)
    out["MFI"] = mfi
    # CMF(20)
    cmf = [None] * len(bars)
    for i in range(19, len(bars)):
        mfv, vsum = 0.0, 0.0
        for j in range(i - 19, i + 1):
            b = bars[j]
            rng = b["high"] - b["low"]
            mult = 0.0 if rng == 0 else ((b["close"] - b["low"]) - (b["high"] - b["close"])) / rng
            mfv += mult * b["volume"]
            vsum += b["volume"]
        cmf[i] = mfv / vsum if vsum else None
    out["CMF"] = cmf
    # rolling VWAP 20
    vwap, vsum = [None] * len(bars), 0.0
    for i in range(len(bars)):
        s = slice(max(0, i - 19), i + 1)
        amt = sum(bars[j]["amount"] for j in range(s.start, s.stop))
        vol_shares = sum(bars[j]["volume"] for j in range(s.start, s.stop)) * 100
        vwap[i] = amt / vol_shares if vol_shares else None
    out["VWAP20"] = vwap
    return out


def turnover_series(bars, float_shares):
    out = []
    for b in bars:
        t = b.get("turnover")
        if t is None and float_shares:
            t = b["volume"] * 100 / float_shares * 100
        out.append(t)
    return out


def boll(bars, n=20, k=2.0):
    close = [b["close"] for b in bars]
    mid = sma(close, n)
    sd = rolling_std(close, n)
    upper = [None if m is None else m + k * s for m, s in zip(mid, sd)]
    lower = [None if m is None else m - k * s for m, s in zip(mid, sd)]
    return {"BOLL_MID": mid, "BOLL_UP": upper, "BOLL_LOW": lower}


def atr(bars, n=14):
    trs = []
    prev = None
    for b in bars:
        if prev is None:
            trs.append(b["high"] - b["low"])
        else:
            trs.append(max(b["high"] - b["low"], abs(b["high"] - prev), abs(b["low"] - prev)))
        prev = b["close"]
    out, prev_atr = [None] * len(bars), None
    for i in range(n - 1, len(bars)):
        if prev_atr is None:
            prev_atr = sum(trs[i - n + 1 : i + 1]) / n
        else:
            prev_atr = (prev_atr * (n - 1) + trs[i]) / n
        out[i] = prev_atr
    return out


def adx(bars, n=14):
    plus_dm, minus_dm, trs = [], [], []
    prev = None
    for b in bars:
        if prev is None:
            plus_dm.append(0.0)
            minus_dm.append(0.0)
            trs.append(b["high"] - b["low"])
        else:
            up_move = b["high"] - prev["high"]
            down_move = prev["low"] - b["low"]
            plus_dm.append(up_move if up_move > down_move and up_move > 0 else 0.0)
            minus_dm.append(down_move if down_move > up_move and down_move > 0 else 0.0)
            trs.append(max(b["high"] - b["low"], abs(b["high"] - prev["close"]), abs(b["low"] - prev["close"])))
        prev = b
    out = [None] * len(bars)
    atr_v = pdi = mdi = dx = adx_v = None
    for i in range(n - 1, len(bars)):
        if atr_v is None:
            atr_v = sum(trs[i - n + 1 : i + 1]) / n
            pdi = 100 * sum(plus_dm[i - n + 1 : i + 1]) / (n * atr_v) if atr_v else 0
            mdi = 100 * sum(minus_dm[i - n + 1 : i + 1]) / (n * atr_v) if atr_v else 0
        else:
            atr_v = (atr_v * (n - 1) + trs[i]) / n
            pdi = (pdi * (n - 1) + 100 * plus_dm[i] / atr_v) / n if atr_v else 0
            mdi = (mdi * (n - 1) + 100 * minus_dm[i] / atr_v) / n if atr_v else 0
        dx = 100 * abs(pdi - mdi) / (pdi + mdi) if (pdi + mdi) else 0
        adx_v = dx if adx_v is None else (adx_v * (n - 1) + dx) / n
        out[i] = adx_v
    return out


# ---------------------------------------------------------------- 汇总
def compute_all(bars, quote=None):
    quote = quote or {}
    close = [b["close"] for b in bars]
    ind = {}
    ind.update({f"MA{w}": sma(close, w) for w in (5, 10, 20, 60)})
    ind.update(boll(bars))
    ind.update(kdj(bars))
    ind.update(macd(bars))
    ind.update(wr(bars, 14))
    ind.update(expma(bars, 12, 50))
    ind.update(arbr(bars, 26))
    ind.update(dpo(bars, 20, 5))
    ind.update(vr(bars, 26, 10))
    ind.update(volume_set(bars))
    ind["TURNOVER"] = turnover_series(bars, quote.get("float_shares"))
    ind["ATR"] = atr(bars, 14)
    ind["ADX"] = adx(bars, 14)

    latest = {k: _r(v[-1]) if v else None for k, v in ind.items()}
    return ind, latest


def detect_signals(bars, ind):
    """扫描最近 8 根K线，输出可解释信号。"""
    n = len(bars)
    if n < 3:
        return []
    signals = []

    def add(i, name, direction, text, strength=2):
        signals.append(
            {
                "date": bars[i]["date"],
                "name": name,
                "direction": direction,
                "text": text,
                "strength": strength,
            }
        )

    start = max(1, n - 8)
    for i in range(start, n):
        # KDJ
        k, d = ind["K"], ind["D"]
        if k[i - 1] is not None and d[i - 1] is not None:
            if k[i] > d[i] and k[i - 1] <= d[i - 1]:
                zone = "超卖区" if k[i - 1] < 20 else ("超买区" if k[i - 1] > 80 else "中性区")
                add(i, "KDJ", "buy", f"KDJ {zone}金叉（K={k[i]:.1f}）", 3 if zone == "超卖区" else 2)
            if k[i] < d[i] and k[i - 1] >= d[i - 1]:
                zone = "超买区" if k[i - 1] > 80 else ("超卖区" if k[i - 1] < 20 else "中性区")
                add(i, "KDJ", "sell", f"KDJ {zone}死叉（K={k[i]:.1f}）", 3 if zone == "超买区" else 2)
            if k[i] > 100 or ind["J"][i] > 100:
                add(i, "KDJ", "info", "J 值超过 100，短线过热", 1)
            if ind["J"][i] < 0:
                add(i, "KDJ", "info", "J 值低于 0，短线超卖", 1)
        # MACD
        dif, dea = ind["DIF"], ind["DEA"]
        if dif[i - 1] is not None:
            if dif[i] > dea[i] and dif[i - 1] <= dea[i - 1]:
                add(i, "MACD", "buy", f"MACD 金叉（DIF={dif[i]:.3f}）", 3 if dif[i] < 0 else 2)
            if dif[i] < dea[i] and dif[i - 1] >= dea[i - 1]:
                add(i, "MACD", "sell", f"MACD 死叉（DIF={dif[i]:.3f}）", 3 if dif[i] > 0 else 2)
        # WR
        w, wprev = ind["WR"][i], ind["WR"][i - 1]
        if None not in (w, wprev):
            if wprev > 80 >= w:
                add(i, "WR", "buy", f"WR 上穿 80 超卖线（{w:.1f}）", 2)
            if wprev < 20 <= w:
                add(i, "WR", "sell", f"WR 下穿 20 超买线（{w:.1f}）", 2)
        # EXPMA
        f, s = ind["EXPMA_FAST"], ind["EXPMA_SLOW"]
        if f[i - 1] is not None:
            if f[i] > s[i] and f[i - 1] <= s[i - 1]:
                add(i, "EXPMA", "buy", "EXPMA 快线上穿慢线（金叉）", 2)
            if f[i] < s[i] and f[i - 1] >= s[i - 1]:
                add(i, "EXPMA", "sell", "EXPMA 快线下穿慢线（死叉）", 2)
        # DPO
        dp, dpprev = ind["DPO"][i], ind["DPO"][i - 1]
        if None not in (dp, dpprev):
            if dp > 0 >= dpprev:
                add(i, "DPO", "buy", "DPO 上穿零轴", 2)
            elif dp < 0 <= dpprev:
                add(i, "DPO", "sell", "DPO 下穿零轴", 2)
        # VR 区域
        v = ind["VR"][i]
        if v is not None:
            if v < 40:
                add(i, "VR", "buy", f"VR={v:.0f}，进入极度超卖区", 2)
            elif v > 350:
                add(i, "VR", "sell", f"VR={v:.0f}，进入超买区", 2)
        # 量能
        rat = ind["VRATIO"][i]
        if rat is not None:
            if rat >= 2.5:
                add(i, "VOL", "info", f"量比 {rat:.2f}，明显放量", 1)
            elif rat < 0.5:
                add(i, "VOL", "info", f"量比 {rat:.2f}，明显缩量", 1)
    # 区间高低点
    high20, low20 = max(b["high"] for b in bars[-20:]), min(b["low"] for b in bars[-20:])
    last = bars[-1]
    if last["close"] >= high20 * 0.999:
        add(n - 1, "PRICE", "buy", "收盘价创 20 日新高", 2)
    if last["close"] <= low20 * 1.001:
        add(n - 1, "PRICE", "info", "收盘价创 20 日新低", 1)
    signals.sort(key=lambda x: (x["date"], x["strength"]), reverse=True)
    return signals[:14]


def build_profile(bars, ind, quote, code=""):
    close = [b["close"] for b in bars]
    pct = [b.get("pct") or 0.0 for b in bars]
    last = bars[-1]
    ma20, ma60 = ind["MA20"][-1], ind["MA60"][-1]
    ma20_prev = ind["MA20"][-6] if len(bars) > 6 else None
    trend = "震荡"
    if ma20 and ma60 and ma20_prev:
        if last["close"] > ma20 > ma60 and ma20 > ma20_prev:
            trend = "上升"
        elif last["close"] < ma20 < ma60 and ma20 < ma20_prev:
            trend = "下降"
    adx_v = ind["ADX"][-1] or 0
    strength = int(max(0, min(100, adx_v * 1.6 if trend != "震荡" else adx_v)))
    support = min(b["low"] for b in bars[-20:])
    resistance = max(b["high"] for b in bars[-20:])
    support60 = min(b["low"] for b in bars[-60:]) if len(bars) >= 60 else support
    resistance60 = max(b["high"] for b in bars[-60:]) if len(bars) >= 60 else resistance

    rets = [pct[i] / 100.0 for i in range(1, len(bars))]
    vol_series = []
    for i in range(20, len(rets) + 1):
        seg = rets[i - 20 : i]
        vol_series.append(pstdev(seg) * math.sqrt(252))
    vol20 = vol_series[-1] if vol_series else 0
    vol60 = (pstdev(rets[-60:]) * math.sqrt(252)) if len(rets) >= 60 else vol20
    rank = sum(1 for v in vol_series if v < vol20) / len(vol_series) if vol_series else 0
    regime = "高波动" if vol20 > 0.45 else ("中波动" if vol20 > 0.25 else "低波动")
    high60 = max(b["high"] for b in bars[-60:]) if len(bars) >= 60 else max(b["high"] for b in bars)
    drawdown = (last["close"] / high60 - 1) * 100 if high60 else 0
    ret20 = (last["close"] / bars[-21]["close"] - 1) * 100 if len(bars) > 21 else 0
    price_rank = sum(1 for c in close[-250:] if c < last["close"]) / len(close[-250:])

    warnings = []

    def warn(level, title, text):
        warnings.append({"level": level, "title": title, "text": text})

    if vol20 > 0.6:
        warn("high", "极端波动", f"20日年化波动率 {vol20:.0%}，超过 60% 阈值，建议仓位不超过 1%-3%")
    elif rank > 0.85:
        warn("medium", "高波动区间", f"当前波动率处于历史 {rank:.0%} 分位，注意回撤风险")
    if (last.get("turnover") or 0) > 20:
        warn("high", "换手过热", f"最新换手率 {last['turnover']:.2f}%，短线博弈激烈")
    if ret20 > 30:
        warn("medium", "短期涨幅过大", f"近 20 日累计涨幅 {ret20:.1f}%，谨防回吐")
    if drawdown < -20:
        warn("medium", "深度回撤", f"距 60 日高点回撤 {drawdown:.1f}%，趋势尚未修复")
    if ma60 and last["close"] < ma60:
        warn("low", "趋势走弱", "收盘价位于 60 日均线下方")
    lim = limit_ratio(code)
    if abs(last.get("pct") or 0) >= lim * 100 - 0.6:
        warn("high", "接近涨跌停", f"最新涨跌幅 {(last.get('pct') or 0):.2f}%，接近 ±{lim*100:.0f}% 限制")
    if quote.get("pe") is not None and quote["pe"] < 0:
        warn("medium", "公司亏损", "市盈率为负，基本面尚未盈利")
    if ind["VRATIO"][-1] and ind["VRATIO"][-1] > 3:
        warn("low", "异常放量", f"量比 {ind['VRATIO'][-1]:.2f}，关注消息面变化")

    anomalies = 0
    for i, b in enumerate(bars):
        if abs((b.get("pct") or 0)) > 21:
            anomalies += 1
        if b.get("volume") == 0 and i and b["close"] != bars[i - 1]["close"]:
            anomalies += 1

    return {
        "trend": {
            "direction": trend,
            "strength": strength,
            "ma20": _r(ma20, 3),
            "ma60": _r(ma60, 3),
            "support": _r(support, 2),
            "resistance": _r(resistance, 2),
            "support60": _r(support60, 2),
            "resistance60": _r(resistance60, 2),
        },
        "volatility": {
            "vol20": _r(vol20, 4),
            "vol60": _r(vol60, 4),
            "percentile": _r(rank, 3),
            "regime": regime,
            "trend": "上升" if vol20 > vol60 * 1.1 else ("下降" if vol20 < vol60 * 0.9 else "平稳"),
        },
        "valuation": {
            "pe": quote.get("pe"),
            "pb": quote.get("pb"),
            "price_percentile": _r(price_rank, 3),
            "drawdown60": _r(drawdown, 2),
            "return20": _r(ret20, 2),
        },
        "warnings": warnings,
        "data_quality": {
            "bars": len(bars),
            "start": bars[0]["date"],
            "end": bars[-1]["date"],
            "anomalies": anomalies,
            "missing": 0,
        },
    }


def limit_ratio(code):
    """按板块返回涨跌幅限制比例。"""
    code = code or ""
    if code.startswith(("688", "689", "300", "301")):
        return 0.20
    if code.startswith(("8", "4", "92")):
        return 0.30
    return 0.10
