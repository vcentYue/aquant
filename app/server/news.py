"""新闻事件：情感打分、事件分类、预警摘要。规则依据配套5与配套17。"""
from __future__ import annotations

POSITIVE = [
    "增持", "回购", "中标", "签订", "签署", "业绩预增", "预增", "扭亏", "分红", "提价",
    "获批", "突破", "合作", "收购", "重组", "降准", "降息", "利好", "上涨", "新高",
    "超预期", "增长", "创新高", "订单", "扩产", "补贴", "减税", "松绑", "入市",
]
NEGATIVE = [
    "减持", "亏损", "预减", "下滑", "处罚", "立案", "退市", "风险提示", "质押", "违规",
    "诉讼", "终止", "失败", "暴跌", "跌停", "商誉减值", "解禁", "利空", "低于预期",
    "下调", "调查", "警示", "违约", "逾期", "冻结", "停产", "召回",
]
EVENT_RULES = [
    ("业绩", ["业绩", "净利润", "营收", "季报", "年报", "预增", "预减", "扭亏", "财报"]),
    ("减持", ["减持", "解禁"]),
    ("增持回购", ["增持", "回购"]),
    ("并购重组", ["收购", "重组", "并购", "合并", "注入"]),
    ("政策", ["央行", "证监会", "国务院", "政策", "指导意见", "降准", "降息", "财政部", "发改委", "监管"]),
    ("订单合作", ["中标", "订单", "合同", "协议", "合作", "签署"]),
    ("分红融资", ["分红", "派息", "定增", "配股", "可转债", "融资"]),
    ("交易提示", ["涨停", "跌停", "异动", "停牌", "复牌"]),
    ("海外", ["美联储", "美股", "欧洲", "日本", "关税", "汇率", "原油", "黄金"]),
    ("风险", ["立案", "处罚", "诉讼", "违规", "退市", "减值", "违约", "质押"]),
]


def classify(text):
    score = 0
    for w in POSITIVE:
        if w in text:
            score += 1
    for w in NEGATIVE:
        if w in text:
            score -= 1
    # 强信号加权
    for w in ("涨停", "跌停", "立案", "退市", "业绩预增", "业绩预减"):
        if w in text:
            score += 1 if w in ("涨停", "业绩预增") else -1
    score = max(-3, min(3, score))
    label = "利好" if score > 0 else ("利空" if score < 0 else "中性")
    event = "其他"
    for name, kws in EVENT_RULES:
        if any(k in text for k in kws):
            event = name
            break
    return score, label, event


def enrich(items, name_map=None):
    out = []
    name_map = name_map or {}
    for it in items:
        text = f"{it.get('title','')} {it.get('summary','')}"
        score, label, event = classify(text)
        codes = it.get("related_codes") or it.get("codes") or []
        names = [name_map.get(c) for c in codes if name_map.get(c)]
        out.append(
            {
                **it,
                "score": score,
                "sentiment": label,
                "event": event,
                "related_names": names[:4],
            }
        )
    return out


def summarize(items):
    by_sent = {"利好": 0, "中性": 0, "利空": 0}
    by_event = {}
    for it in items:
        by_sent[it["sentiment"]] = by_sent.get(it["sentiment"], 0) + 1
        by_event[it["event"]] = by_event.get(it["event"], 0) + 1
    events = [{"event": k, "count": v} for k, v in by_event.items()]
    events.sort(key=lambda x: x["count"], reverse=True)
    alerts = [
        {"title": it["title"], "time": it.get("time"), "sentiment": it["sentiment"], "event": it["event"]}
        for it in items
        if it["score"] <= -1
    ][:8]
    return {"sentiment": by_sent, "events": events[:8], "alerts": alerts, "total": len(items)}
