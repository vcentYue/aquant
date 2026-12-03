"""回测引擎：双均线 / 布林带 / KDJ / MACD / EXPMA / 突破。

成本模型、T+1、涨跌停约束依据配套1《回测引擎与风控评估模块技术规范》
和配套4《A股交易规则约束全集》。
"""
from __future__ import annotations

import math
from datetime import date
from statistics import mean, stdev

from .indicators import adx, boll, ema, kdj, macd, sma


# ------------------------------------------------------------ 策略信号
def _target(bars, strategy, p):
    """返回与 bars 对齐的目标仓位（0/1），信号在收盘时产生。"""
    n = len(bars)
    close = [b["close"] for b in bars]
    target = [0] * n
    if strategy == "ma_cross":
        fast = sma(close, int(p.get("fast", 20)))
        slow = sma(close, int(p.get("slow", 60)))
        for i in range(n):
            if fast[i] is None or slow[i] is None:
                continue
            ok = fast[i] > slow[i]
            if p.get("trend_filter", True) and slow[i]:
                ok = ok and abs(fast[i] - slow[i]) / slow[i] > 0.02
            target[i] = 1 if ok else 0
    elif strategy == "boll_reversion":
        nb = int(p.get("n", 20))
        k = float(p.get("k", 2.0))
        b = boll(bars, nb, k)
        for i in range(n):
            if b["BOLL_LOW"][i] is None:
                continue
            if close[i] < b["BOLL_LOW"][i]:
                target[i] = 1
            elif close[i] > b["BOLL_MID"][i]:
                target[i] = 0
            else:
                target[i] = target[i - 1] if i else 0
    elif strategy == "kdj_cross":
        kd = kdj(bars, int(p.get("n", 9)), int(p.get("m1", 3)), int(p.get("m2", 3)))
        ob, os_ = float(p.get("overbought", 80)), float(p.get("oversold", 20))
        pos = 0
        for i in range(1, n):
            k1, d1 = kd["K"][i], kd["D"][i]
            k0, d0 = kd["K"][i - 1], kd["D"][i - 1]
            if pos == 0 and k1 > d1 and k0 <= d0 and k0 < os_:
                pos = 1
            elif pos == 1 and k1 < d1 and k0 >= d0 and k0 > ob:
                pos = 0
            target[i] = pos
    elif strategy == "macd_cross":
        m = macd(bars, int(p.get("fast", 12)), int(p.get("slow", 26)), int(p.get("signal", 9)))
        pos = 0
        for i in range(1, n):
            dif, dea = m["DIF"], m["DEA"]
            if pos == 0 and dif[i] > dea[i] and dif[i - 1] <= dea[i - 1]:
                if not p.get("zero_filter", False) or dif[i] < 0:
                    pos = 1
            elif pos == 1 and dif[i] < dea[i] and dif[i - 1] >= dea[i - 1]:
                pos = 0
            target[i] = pos
    elif strategy == "expma_cross":
        ef = ema(close, int(p.get("fast", 12)))
        es = ema(close, int(p.get("slow", 50)))
        for i in range(n):
            if ef[i] is None or es[i] is None:
                continue
            target[i] = 1 if ef[i] > es[i] else 0
    elif strategy == "breakout":
        lb = int(p.get("lookback", 20))
        ex = int(p.get("exit_lookback", 10))
        hh = [max(close[max(0, i - lb + 1) : i + 1]) for i in range(n)]
        ll = [min(close[max(0, i - ex + 1) : i + 1]) for i in range(n)]
        pos = 0
        for i in range(1, n):
            if pos == 0 and close[i] >= hh[i - 1]:
                pos = 1
            elif pos == 1 and close[i] <= ll[i - 1]:
                pos = 0
            target[i] = pos
    return target


# ------------------------------------------------------------ 交易成本
def trade_cost(amount, direction, trade_date, cfg):
    commission = max(amount * cfg["commission"], 5.0)
    transfer = amount * cfg["transfer_fee"]
    stamp = 0.0
    if direction == "sell":
        rate = 0.0005 if str(trade_date) >= "2023-08-28" else 0.001
        stamp = amount * rate
    return commission + transfer + stamp


def limit_ratio(code):
    code = code or ""
    if code.startswith(("688", "689", "300", "301")):
        return 0.20
    if code.startswith(("8", "4", "92")):
        return 0.30
    return 0.10


# ------------------------------------------------------------ 回测主循环
def run_backtest(code, name, bars, bench_bars, cfg):
    strategy = cfg.get("strategy", "ma_cross")
    params = cfg.get("params") or {}
    capital = float(cfg.get("capital", 100000))
    costs = {
        "commission": float(cfg.get("commission", 0.00025)),
        "transfer_fee": float(cfg.get("transfer_fee", 0.00002)),
    }
    slippage = float(cfg.get("slippage_bp", 3)) / 10000
    start = cfg.get("start") or ""
    end = cfg.get("end") or ""

    target = _target(bars, strategy, params)
    dates = [b["date"] for b in bars]
    start_idx = next((i for i, d in enumerate(dates) if d >= start), 0) if start else 0
    end_idx = next((i for i, d in enumerate(dates) if d > end), len(bars)) - 1 if end else len(bars) - 1
    start_idx = max(start_idx, 1)
    if end_idx <= start_idx:
        raise ValueError("回测区间内缺少数据")

    lim = limit_ratio(code)
    cash = capital
    shares = 0
    buy_date = None
    buy_price = 0.0
    buy_cost = 0.0
    buy_total = 0.0
    equity_curve, trades = [], []
    pending = None  # 上一交易日收盘产生的意图
    prev_equity = capital
    peak = capital
    max_dd = 0.0
    dd_start = None
    longest_dd = 0

    for i in range(start_idx, end_idx + 1):
        bar = bars[i]
        prev_close = bars[i - 1]["close"]
        # ---------- 开盘执行昨日信号
        if pending == "buy" and shares == 0:
            open_p = bar["open"]
            limit_up = prev_close * (1 + lim)
            if open_p < limit_up * 0.999:
                px = open_p * (1 + slippage)
                lots = int(cash / (px * (1 + costs["commission"] + costs["transfer_fee"])) / 100)
                if lots > 0:
                    amount = lots * 100 * px
                    fee = trade_cost(amount, "buy", bar["date"], costs)
                    if amount + fee <= cash:
                        cash -= amount + fee
                        shares = lots * 100
                        buy_date = bar["date"]
                        buy_price = px
                        buy_cost = amount + fee
                        buy_total = amount + fee
        elif pending == "sell" and shares > 0:
            open_p = bar["open"]
            limit_down = prev_close * (1 - lim)
            if open_p > limit_down * 1.001 and buy_date != bar["date"]:
                px = open_p * (1 - slippage)
                amount = shares * px
                fee = trade_cost(amount, "sell", bar["date"], costs)
                net = amount - fee
                cash += net
                pnl = net - buy_total
                trades.append(
                    {
                        "buy_date": buy_date,
                        "sell_date": bar["date"],
                        "buy_price": round(buy_price, 3),
                        "sell_price": round(px, 3),
                        "shares": shares,
                        "pnl": round(pnl, 2),
                        "pnl_pct": round(pnl / buy_total * 100, 2) if buy_total else 0.0,
                        "hold_days": _days_between(buy_date, bar["date"]),
                        "reason": "信号卖出",
                    }
                )
                shares = 0
                buy_date = None
                buy_price = 0.0
                buy_total = 0.0
        pending = None

        # ---------- 收盘估值
        equity = cash + shares * bar["close"]
        benchmark = None
        equity_curve.append(
            {
                "date": bar["date"],
                "strategy": round(equity, 2),
                "benchmark": None,
            }
        )
        prev_equity = equity
        if equity > peak:
            peak = equity
            dd_start = None
        dd = equity / peak - 1
        max_dd = min(max_dd, dd)
        if dd < 0:
            if dd_start is None:
                dd_start = bar["date"]
            longest_dd = max(longest_dd, _days_between(dd_start, bar["date"]))
        # ---------- 次日意图
        if i < end_idx:
            if target[i] == 1 and shares == 0:
                pending = "buy"
            elif target[i] == 0 and shares > 0:
                pending = "sell"

    # 期末平仓
    if shares > 0:
        bar = bars[end_idx]
        px = bar["close"] * (1 - slippage)
        amount = shares * px
        fee = trade_cost(amount, "sell", bar["date"], costs)
        net = amount - fee
        cash += net
        pnl = net - buy_total
        trades.append(
            {
                "buy_date": buy_date,
                "sell_date": bar["date"],
                "buy_price": round(buy_price, 3),
                "sell_price": round(px, 3),
                "shares": shares,
                "pnl": round(pnl, 2),
                "pnl_pct": round(pnl / buy_total * 100, 2) if buy_total else 0.0,
                "hold_days": _days_between(buy_date, bar["date"]),
                "reason": "期末平仓",
            }
        )
        equity_curve[-1]["strategy"] = round(cash, 2)
        shares = 0

    # 基准对齐
    bench_map = {b["date"]: b["close"] for b in bench_bars}
    base_bench = None
    for row in equity_curve:
        b = bench_map.get(row["date"])
        if b is None:
            row["benchmark"] = None
            continue
        if base_bench is None:
            base_bench = b
        row["benchmark"] = round(capital * b / base_bench, 2)

    eq = [r["strategy"] for r in equity_curve]
    metrics, stats = performance(eq, equity_curve, trades)
    warnings = []
    min_price = min(b["close"] for b in bars[start_idx : end_idx + 1])
    if min_price * 100 > capital:
        warnings.append(f"初始资金不足以买入一手（区间最低价约需 {min_price * 100:,.0f} 元），请提高本金")
    if len(trades) < 5:
        warnings.append("交易样本过少（<5 笔），统计结论不稳健")
    if metrics["max_drawdown_raw"] < -0.3:
        warnings.append(f"最大回撤 {metrics['max_drawdown_raw']:.1%}，超出常见风控阈值")
    if metrics["sharpe_raw"] < 0.5:
        warnings.append("夏普比率低于 0.5，风险调整后收益偏弱")
    if stats.get("profit_factor_raw", 0) < 1:
        warnings.append("盈亏比小于 1，当前参数下亏多赚少")

    return {
        "code": code,
        "name": name,
        "strategy": strategy,
        "params": params,
        "range": {"start": equity_curve[0]["date"], "end": equity_curve[-1]["date"]},
        "capital": capital,
        "equity": equity_curve,
        "trades": trades[-80:],
        "trade_count": len(trades),
        "metrics": metrics["display"],
        "raw": {k: v for k, v in metrics.items() if k.endswith("_raw")},
        "stats": stats,
        "warnings": warnings,
        "benchmark_name": "沪深300",
    }


def _days_between(a, b):
    try:
        d1 = date.fromisoformat(str(a)[:10])
        d2 = date.fromisoformat(str(b)[:10])
        return max(1, (d2 - d1).days)
    except Exception:
        return 0


# ------------------------------------------------------------ 绩效评估
def performance(eq, curve, trades):
    if len(eq) < 2:
        empty = {"display": [], "max_drawdown_raw": 0, "sharpe_raw": 0}
        return empty, {}
    rets = [eq[i] / eq[i - 1] - 1 for i in range(1, len(eq))]
    total = eq[-1] / eq[0] - 1
    n_years = len(rets) / 252
    ann = (1 + total) ** (1 / n_years) - 1 if n_years > 0 else 0
    peak, dd_list, max_dd = eq[0], [], 0.0
    for v in eq:
        peak = max(peak, v)
        dd = v / peak - 1
        dd_list.append(dd)
        max_dd = min(max_dd, dd)
    # 最长回撤持续（交易日）
    longest, cur = 0, 0
    for dd in dd_list:
        if dd < 0:
            cur += 1
            longest = max(longest, cur)
        else:
            cur = 0
    rf = 0.025 / 252
    excess = [r - rf for r in rets]
    sd = stdev(rets) if len(rets) > 1 else 0
    sharpe = math.sqrt(252) * mean(excess) / sd if sd else 0
    downs = [r for r in rets if r < 0]
    dsd = math.sqrt(sum(r * r for r in downs) / len(downs)) if downs else 0
    sortino = math.sqrt(252) * mean(excess) / dsd if dsd else 0
    calmar = ann / abs(max_dd) if max_dd else 0

    wins = [t for t in trades if (t.get("pnl") or 0) > 0]
    losses = [t for t in trades if (t.get("pnl") or 0) < 0]
    win_rate = len(wins) / len(trades) if trades else 0
    avg_win = mean([t["pnl"] for t in wins]) if wins else 0
    avg_loss = abs(mean([t["pnl"] for t in losses])) if losses else 0
    pf = avg_win / avg_loss if avg_loss else 0
    avg_hold = mean([t["hold_days"] for t in trades]) if trades else 0
    total_pnl = sum(t.get("pnl") or 0 for t in trades)

    var95 = _percentile(rets, 5)
    var99 = _percentile(rets, 1)
    cvar95 = mean([r for r in rets if r <= var95]) if rets else 0
    cvar99 = mean([r for r in rets if r <= var99]) if rets else 0
    extreme = [r for r in rets if r < -0.03]
    skew = _skew(rets)
    kurt = _kurt(rets)

    # 基准对比
    bench_rets = []
    bench_vals = [r["benchmark"] for r in curve if r.get("benchmark") is not None]
    for i in range(1, len(bench_vals)):
        bench_rets.append(bench_vals[i] / bench_vals[i - 1] - 1)
    if len(bench_rets) == len(rets):
        bmean = mean(bench_rets)
        bvar = sum((x - bmean) ** 2 for x in bench_rets)
        cov = sum((rets[i] - mean(rets)) * (bench_rets[i] - bmean) for i in range(len(rets)))
        beta = cov / bvar if bvar else 0
        b_total = bench_vals[-1] / bench_vals[0] - 1 if bench_vals else 0
        excess_ann = ann - ((1 + b_total) ** (1 / n_years) - 1 if n_years > 0 else 0)
    else:
        beta, b_total, excess_ann = None, None, None

    display = [
        {"name": "总收益率", "value": f"{total:.2%}", "raw": round(total, 4), "hint": "区间累计收益"},
        {"name": "年化收益率", "value": f"{ann:.2%}", "raw": round(ann, 4), "hint": "按 252 交易日折算"},
        {"name": "最大回撤", "value": f"{max_dd:.2%}", "raw": round(max_dd, 4), "hint": "峰值到谷底的最大跌幅"},
        {"name": "最长回撤天数", "value": f"{longest} 天", "raw": longest, "hint": "连续处于水下最长交易日"},
        {"name": "夏普比率", "value": f"{sharpe:.2f}", "raw": round(sharpe, 3), "hint": "无风险利率 2.5%"},
        {"name": "索提诺比率", "value": f"{sortino:.2f}", "raw": round(sortino, 3), "hint": "仅惩罚下行波动"},
        {"name": "卡玛比率", "value": f"{calmar:.2f}", "raw": round(calmar, 3), "hint": "年化收益 / 最大回撤"},
        {"name": "胜率", "value": f"{win_rate:.1%}", "raw": round(win_rate, 3), "hint": f"{len(wins)} 胜 / {len(trades)} 笔"},
        {"name": "盈亏比", "value": f"{pf:.2f}", "raw": round(pf, 2), "hint": "平均盈利 / 平均亏损"},
        {"name": "交易次数", "value": f"{len(trades)} 笔", "raw": len(trades), "hint": "完整买卖为一笔"},
        {"name": "平均持仓", "value": f"{avg_hold:.0f} 天", "raw": round(avg_hold, 1), "hint": "自然日"},
        {"name": "累计盈亏", "value": f"{total_pnl:,.0f} 元", "raw": round(total_pnl, 2), "hint": "已实现盈亏"},
    ]
    stats = {
        "var95": f"{var95:.2%}",
        "cvar95": f"{cvar95:.2%}",
        "var99": f"{var99:.2%}",
        "cvar99": f"{cvar99:.2%}",
        "extreme_days": len(extreme),
        "extreme_avg": f"{mean(extreme):.2%}" if extreme else "N/A",
        "skew": round(skew, 3),
        "kurtosis": round(kurt, 3),
        "beta": round(beta, 3) if beta is not None else None,
        "benchmark_return": f"{b_total:.2%}" if b_total is not None else None,
        "excess_annual": f"{excess_ann:.2%}" if excess_ann is not None else None,
        "win_rate": f"{win_rate:.1%}",
        "profit_factor": f"{pf:.2f}",
        "profit_factor_raw": pf,
        "avg_hold_days": round(avg_hold, 1),
        "avg_win": round(avg_win, 2),
        "avg_loss": round(avg_loss, 2),
    }
    return {
        "display": display,
        "max_drawdown_raw": max_dd,
        "sharpe_raw": sharpe,
        "total_raw": total,
        "ann_raw": ann,
    }, stats


def _percentile(vals, pct):
    if not vals:
        return 0.0
    s = sorted(vals)
    k = (len(s) - 1) * pct / 100
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return s[int(k)]
    return s[f] * (c - k) + s[c] * (k - f)


def _skew(vals):
    n = len(vals)
    if n < 3:
        return 0.0
    m = mean(vals)
    sd = stdev(vals)
    if not sd:
        return 0.0
    return sum(((x - m) / sd) ** 3 for x in vals) * n / ((n - 1) * (n - 2))


def _kurt(vals):
    n = len(vals)
    if n < 4:
        return 0.0
    m = mean(vals)
    sd = stdev(vals)
    if not sd:
        return 0.0
    return sum(((x - m) / sd) ** 4 for x in vals) * n * (n + 1) / ((n - 1) * (n - 2) * (n - 3)) - 3 * (n - 1) ** 2 / ((n - 2) * (n - 3))

