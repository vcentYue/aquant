"""文档库：28 篇社区 Skill 原文的索引、阅读与检索。"""
from __future__ import annotations

import os
import re

DOCS_DIR = os.environ.get("DOCS_DIR", "/app/docs")

CATEGORY = {
    1: "主 Skill",
    2: "技术规范",
    3: "技术规范",
    4: "技术规范",
    5: "技术规范",
    6: "技术规范",
    7: "工具配置",
    8: "时间工具",
    9: "技术指标",
    10: "技术指标",
    11: "技术指标",
    12: "技术指标",
    13: "技术指标",
    14: "技术指标",
    15: "技术指标",
    16: "技术指标",
    17: "技术指标",
    18: "数据模块",
    19: "数据模块",
    20: "数据模块",
    21: "数据模块",
    22: "数据模块",
    23: "数据模块",
    24: "数据模块",
    25: "数据模块",
    26: "数据模块",
    27: "数据模块",
    28: "一体化框架",
}


def _parse(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    meta = {}
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            for line in parts[1].strip().splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    v = v.strip()
                    if v.startswith('"') and v.endswith('"'):
                        v = v[1:-1]
                    meta[k.strip()] = v
            body = parts[2].lstrip("\n")
    return meta, body


def _summary(body):
    lines = []
    for raw in body.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(("#", "```", "|", "!", ">", "-", "*", "name:", "description:", "url:")):
            continue
        if re.match(r"^\d+\.", line):
            continue
        lines.append(re.sub(r"[`*_\[\]]", "", line))
        if sum(len(x) for x in lines) > 90:
            break
    s = " ".join(lines)
    return (s[:110] + "…") if len(s) > 110 else s


def _index():
    items = []
    if not os.path.isdir(DOCS_DIR):
        return items
    for fn in sorted(os.listdir(DOCS_DIR)):
        if not fn.endswith(".md"):
            continue
        m = re.match(r"(\d+)-(\d+)-(.*)\.md$", fn)
        if not m:
            continue
        idx, topic_id, _slug = int(m.group(1)), m.group(2), m.group(3)
        meta, body = _parse(os.path.join(DOCS_DIR, fn))
        title = meta.get("title", fn)
        title = re.sub(r"（配套\d+）|\(配套\d+\)", "", title).strip()
        items.append(
            {
                "id": idx,
                "topic_id": topic_id,
                "title": title,
                "category": CATEGORY.get(idx, "其他"),
                "summary": _summary(body),
                "url": meta.get("url", f"https://forum.trae.cn/t/topic/{topic_id}"),
                "created": meta.get("created", "")[:10],
                "chars": len(body),
                "read_minutes": max(1, round(len(body) / 500)),
            }
        )
    items.sort(key=lambda x: x["id"])
    return items


def list_docs():
    return _index()


def get_doc(idx):
    for item in _index():
        if item["id"] == int(idx):
            fn = next(
                (f for f in os.listdir(DOCS_DIR) if f.startswith(f"{int(idx):02d}-")),
                None,
            )
            if not fn:
                return None
            meta, body = _parse(os.path.join(DOCS_DIR, fn))
            return {**item, "content": body}
    return None


def search(q):
    q = (q or "").strip()
    if not q:
        return []
    hits = []
    for item in _index():
        if q.lower() in item["title"].lower() or q in item["summary"]:
            hits.append({**item, "snippet": item["summary"]})
            continue
        doc = get_doc(item["id"])
        if not doc:
            continue
        content = doc["content"]
        pos = content.lower().find(q.lower())
        if pos >= 0:
            snippet = content[max(0, pos - 45) : pos + 75].replace("\n", " ")
            hits.append({**item, "snippet": "…" + snippet + "…"})
    return hits

