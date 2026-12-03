"""股市时间校准：多格式解析、多时区换算、A股交易时段判断。"""
from __future__ import annotations

from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

CST = ZoneInfo("Asia/Shanghai")
ZONES = [
    ("北京时间", "Asia/Shanghai"),
    ("UTC", "UTC"),
    ("美东时间", "America/New_York"),
    ("伦敦时间", "Europe/London"),
    ("东京时间", "Asia/Tokyo"),
]

FORMATS = [
    ("Unix 秒级时间戳", "1795759436"),
    ("Unix 毫秒级时间戳", "1795759436000"),
    ("ISO 8601", "2026-11-27T14:03:56"),
    ("RFC 3339 / 带时区", "2026-11-27T14:03:56+08:00"),
    ("UTC (Z 结尾)", "2026-11-27T06:03:56Z"),
    ("中式日期时间", "2026-11-27 14:03:56"),
    ("中文日期", "2026/11/27 14:03"),
    ("纯日期", "2026-11-27"),
    ("紧凑日期", "20261127"),
    ("Tushare / 东方财富", "20261127 14:03:56"),
    ("美股 / Yahoo", "2026-11-27T06:03:56.000Z"),
]


def _from_timestamp(v: str):
    num = float(v)
    if abs(num) > 1e15:
        return datetime.fromtimestamp(num / 1e6, tz=timezone.utc), "微秒时间戳"
    if abs(num) > 1e11:
        return datetime.fromtimestamp(num / 1e3, tz=timezone.utc), "毫秒时间戳"
    return datetime.fromtimestamp(num, tz=timezone.utc), "秒级时间戳"


def parse(value: str):
    v = str(value).strip()
    if not v:
        raise ValueError("请输入要转换的时间")
    if v.isdigit() and len(v) == 14 and v[:2] in ("19", "20"):
        return datetime.strptime(v, "%Y%m%d%H%M%S").replace(tzinfo=CST), "紧凑日期时间"
    if v.isdigit() and len(v) == 8 and v[:2] in ("19", "20"):
        return datetime.strptime(v, "%Y%m%d").replace(tzinfo=CST), "紧凑日期"
    if v.replace(".", "", 1).lstrip("-").isdigit() and len(v.replace(".", "").lstrip("-")) >= 8:
        dt, label = _from_timestamp(v)
        return dt, label
    iso = v.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso)
        label = "ISO 8601 / RFC 3339"
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=CST)
        return dt, label
    except ValueError:
        pass
    for fmt, label in [
        ("%Y-%m-%d %H:%M:%S", "中式日期时间"),
        ("%Y/%m/%d %H:%M:%S", "中文日期时间"),
        ("%Y-%m-%d %H:%M", "中式日期时间"),
        ("%Y/%m/%d %H:%M", "中文日期时间"),
        ("%Y%m%d %H%M%S", "Tushare 格式"),
        ("%Y%m%d%H%M%S", "紧凑日期时间"),
        ("%Y-%m-%d", "纯日期"),
        ("%Y/%m/%d", "纯日期"),
        ("%Y%m%d", "紧凑日期"),
    ]:
        try:
            dt = datetime.strptime(v, fmt)
            return dt.replace(tzinfo=CST), label
        except ValueError:
            continue
    raise ValueError("无法识别的时间格式，请参考下方支持的格式示例")


def market_status(dt_cst):
    if dt_cst.weekday() >= 5:
        return {"status": "休市", "detail": "周末休市", "open": False}
    t = dt_cst.time()
    if time(9, 15) <= t < time(9, 25):
        return {"status": "集合竞价", "detail": "09:15-09:25 开盘集合竞价", "open": True}
    if time(9, 30) <= t < time(11, 30):
        return {"status": "交易中", "detail": "上午连续竞价 09:30-11:30", "open": True}
    if time(11, 30) <= t < time(13, 0):
        return {"status": "午间休市", "detail": "11:30-13:00 午间休市", "open": False}
    if time(13, 0) <= t < time(15, 0):
        return {"status": "交易中", "detail": "下午连续竞价 13:00-15:00", "open": True}
    if time(15, 0) <= t < time(15, 30):
        return {"status": "已收盘", "detail": "15:00 收盘，15:00-15:30 盘后固定价格交易", "open": False}
    return {"status": "休市", "detail": "非交易时段", "open": False}


def convert(value, tz="Asia/Shanghai"):
    dt, fmt_label = parse(value)
    dt_cst = dt.astimezone(CST)
    zones = []
    for name, zone in ZONES:
        zones.append(
            {
                "name": name,
                "zone": zone,
                "datetime": dt.astimezone(ZoneInfo(zone)).strftime("%Y-%m-%d %H:%M:%S"),
                "date": dt.astimezone(ZoneInfo(zone)).strftime("%Y-%m-%d"),
            }
        )
    return {
        "input": str(value),
        "format": fmt_label,
        "epoch": int(dt.timestamp()),
        "zones": zones,
        "market": market_status(dt_cst),
        "trading_day": dt_cst.strftime("%Y-%m-%d"),
        "weekday": ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][dt_cst.weekday()],
        "is_weekend": dt_cst.weekday() >= 5,
    }
