"""多因子选股：动量 / 估值 / 流动性 / 资金流打分与风险标注。"""
from __future__ import annotations

import math


DEFAULT_WEIGHTS = {"momentum": 0.35, "value": 0.20, "liquidity": 0.25, "flow": 0.20}


def _valid(v):
    return v is not None and not (isinstance(v, float) and math.isnan(v))


def _pct_rank(values):
    """values: list[float|None] -> 0~1 分位（越大越好）。None 记 0。"""
    indexed = [(i, v) for i, v in enumerate(values) if _valid(v)]
    ranks = [0.0] * len(values)
    if len(indexed) <= 1:
        return ranks
    indexed.sort(key=lambda x: x[1])
    for rank, (i, _) in enumerate(indexed):
        ranks[i] = rank / (len(indexed) - 1)
    return ranks


def screen(rows, weights=None, filters=None, top_n=20):
    weights = {**DEFAULT_WEIGHTS, **(weights or {})}
    filters = filters or {}
    exclude_st = filters.get("exclude_st", True)
    min_turnover = float(filters.get("min_turnover", 0.5))
    max_turnover = float(filters.get("max_turnover", 30.0))
    max_pe = float(filters.get("max_pe", 200.0))
    min_mcap_yi = float(filters.get("min_mcap", 30.0))  # 亿元

    universe = []
    for r in rows:
        name = r.get("name") or ""
        if not r.get("code") or not r.get("price"):
            continue
        if exclude_st and ("ST" in name.upper() or "退" in name):
            continue
        turnover = r.get("turnover")
        if turnover is not None and not (min_turnover <= turnover <= max_turnover):
            continue
        mcap = (r.get("total_mcap") or 0) / 1e8
        if mcap and mcap < min_mcap_yi:
            continue
        pe = r.get("pe")
        if pe is not None and pe > max_pe:
            continue
        if (r.get("amount") or 0) < 3e7:
            continue
        universe.append(r)

    if not universe:
        return {
            "count": 0,
            "candidates": [],
            "industry": [],
            "portfolio": [],
            "weights": weights,
            "filters": filters,
            "source": rows and "akshare" or "sample",
        }

    momentum_vals = [r.get("momentum_60d") for r in universe]
    value_vals, flow_vals, liq_vals = [], [], []
    for r in universe:
        pe, pb = r.get("pe"), r.get("pb")
        if pe is None or pe <= 0:
            value_vals.append(None)
        else:
            # PE、PB 越低越好
            val = -(math.log(max(pe, 1.0)) * 0.6 + math.log(max(pb or 1.0, 0.1)) * 0.4)
            value_vals.append(val)
        amount = r.get("amount") or 0
        liq_vals.append(math.log(amount) if amount > 0 else None)
        flow = r.get("fund_flow")
        flow_vals.append(flow / amount * 100 if flow is not None and amount else None)

    mom_rank = _pct_rank(momentum_vals)
    val_rank = _pct_rank(value_vals)
    liq_rank = _pct_rank(liq_vals)
    flow_rank = _pct_rank(flow_vals)
    total_w = sum(weights.values()) or 1.0

    cands = []
    for i, r in enumerate(universe):
        score = (
            mom_rank[i] * weights["momentum"]
            + val_rank[i] * weights["value"]
            + liq_rank[i] * weights["liquidity"]
            + flow_rank[i] * weights["flow"]
        ) / total_w * 100
        tags = risk_tags(r)
        cands.append(
            {
                "code": r["code"],
                "name": r["name"],
                "industry": r.get("industry") or "其他",
                "price": r.get("price"),
                "pct": r.get("pct"),
                "turnover": r.get("turnover"),
                "pe": r.get("pe"),
                "pb": r.get("pb"),
                "mcap_yi": round((r.get("total_mcap") or 0) / 1e8, 1),
                "amount_yi": round((r.get("amount") or 0) / 1e8, 2),
                "momentum_60d": r.get("momentum_60d"),
                "fund_flow_yi": round((r.get("fund_flow") or 0) / 1e8, 2),
                "score": round(score, 1),
                "factor_scores": {
                    "momentum": round(mom_rank[i] * 100, 0),
                    "value": round(val_rank[i] * 100, 0),
                    "liquidity": round(liq_rank[i] * 100, 0),
                    "flow": round(flow_rank[i] * 100, 0),
                },
                "tags": tags,
            }
        )
    cands.sort(key=lambda x: x["score"], reverse=True)
    top = cands[: max(1, min(int(top_n), 100))]
    weight = round(min(0.2, 1.0 / max(len(top[:5]), 1)), 4)
    portfolio = [
        {"code": c["code"], "name": c["name"], "weight": weight, "score": c["score"]}
        for c in top[:5]
    ]
    industry = industry_distribution(top)
    return {
        "count": len(universe),
        "candidates": top,
        "portfolio": portfolio,
        "industry": industry,
        "weights": weights,
        "filters": filters,
        "source": universe[0].get("source", "akshare"),
    }


def risk_tags(r):
    tags = []
    pct = r.get("pct") or 0
    turnover = r.get("turnover") or 0
    pe = r.get("pe")
    mcap = (r.get("total_mcap") or 0) / 1e8
    mom = r.get("momentum_60d") or 0
    amount = (r.get("amount") or 0) / 1e8
    if pe is not None and pe <= 0:
        tags.append({"level": "high", "text": "亏损"})
    if turnover >= 20:
        tags.append({"level": "high", "text": "换手过热"})
    if pct >= 9.5:
        tags.append({"level": "high", "text": "接近涨停"})
    if mom >= 80:
        tags.append({"level": "medium", "text": "60日涨幅过大"})
    if mom <= -40:
        tags.append({"level": "medium", "text": "趋势破位"})
    if mcap and mcap < 50:
        tags.append({"level": "medium", "text": "小市值"})
    if amount < 1:
        tags.append({"level": "low", "text": "流动性偏弱"})
    if not tags:
        tags.append({"level": "low", "text": "正常"})
    return tags[:4]


def industry_distribution(cands):
    agg = {}
    for c in cands:
        ind = c["industry"]
        agg[ind] = agg.get(ind, 0) + 1
    items = [{"industry": k, "count": v} for k, v in agg.items()]
    items.sort(key=lambda x: x["count"], reverse=True)
    return items[:10]
