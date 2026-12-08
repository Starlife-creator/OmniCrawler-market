"""日期时间归一插件：把多来源的时间写法收敛成 ISO 8601。

## 为什么需要

跨站采集的时间列能同时出现这些形态：

  2026-11-30          2026/11/30        20261130
  2026年11月30日       11月30日          30 Nov 2026
  3 小时前 / 昨天 / 刚刚                  2026-11-30T08:00:00+08:00

下游要做时间排序或窗口筛选时，字符串比较是错的（`2026/11/30` < `2026-1-5` 之类）。

## 判据（不猜）

1. **只认确定性映射**：明确的年月日格式、明确的相对时间词。
2. **无法确定时标 `unparsed`**，不猜。典型：`11月30日` 没有年份 —— 需要调用方给
   `default_year`，否则不解析（猜错年份比不解析更糟）。
3. **相对时间需要基准**：`3 小时前` 只有在调用方给 `now` 时才算；
   否则标 `relative_unresolved`。
4. **时区必须显式**：串里没时区时按调用方给的 `assume_tz`（默认 +08:00），
   并在结果里写明 `assumed_tz` 让用户能复核。

## 契约约束

运行于隔离沙箱子进程，**不能 import omnicrawler**；只用标准库；无 IO、不读系统时钟
（`now` 由调用方传，保证可复现）。
"""

import re
from datetime import datetime, timedelta, timezone

PLUGIN_METADATA = {
    "name": "date-normalizer",
    "version": "1.0.2",
    "description": "日期时间归一为 ISO 8601；不确定就标 unparsed，不猜",
    "plugin_types": ["transformer"],
    "permissions": [],
    "license": "MIT",
    "execution_mode": "subprocess",
    "dependencies": [],
}

_ISO_RE = re.compile(
    r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ](\d{1,2}):(\d{2})(?::(\d{2}))?)?"
    r"(Z|[+-]\d{2}:?\d{2})?$"
)
_SLASH_RE = re.compile(r"^(\d{4})/(\d{1,2})/(\d{1,2})$")
_COMPACT_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_CN_RE = re.compile(r"^(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日$")
_CN_MONTH_DAY_RE = re.compile(r"^(\d{1,2})\s*月\s*(\d{1,2})\s*日$")
_EN_RE = re.compile(r"^(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})$")
_EN_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

#: 相对时间词 → 相对「今天零点」的天偏移。
_REL_DAYS = {
    "今天": 0, "今日": 0, "昨天": -1, "昨日": -1, "前天": -2,
    "明天": 1, "后天": 2,
}

#: 「N 个单位之前」的单位 → 秒。
_REL_UNITS = {"秒": 1, "分钟": 60, "小时": 3600, "天": 86400, "周": 604800}
_REL_AGO_RE = re.compile(r"^(\d+)\s*(秒|分钟|小时|天|周)\s*(?:之?前|ago)$")


def _tz(name: str):
    if not isinstance(name, str):
        raise ValueError("时区须为 UTC、Z 或 ±HH:MM")
    name = name.strip()
    if name.upper() in {"Z", "UTC"}:
        return timezone.utc
    match = re.fullmatch(r"([+-])([0-9]{2}):?([0-9]{2})", name)
    if not match:
        raise ValueError("时区须为 UTC、Z 或 ±HH:MM")
    sign, hours, minutes = match.groups()
    if int(hours) > 23 or int(minutes) > 59:
        raise ValueError("时区偏移超出范围（小时 00–23，分钟 00–59）")
    delta = timedelta(hours=int(hours), minutes=int(minutes))
    return timezone(-delta if sign == "-" else delta)


def _default_tz(assume_tz: str):
    # Keep the earlier positive HHMM / HH:MM convenience forms for options only.
    if isinstance(assume_tz, str) and re.fullmatch(r"[0-9]{2}:?[0-9]{2}", assume_tz.strip()):
        assume_tz = "+" + assume_tz.strip()
    try:
        return _tz(assume_tz)
    except ValueError as exc:
        raise ValueError("assume_tz: " + str(exc)) from exc


def parse(value, *, now=None, assume_tz="+08:00", default_year=None):
    """解析一条时间字符串；返回 `{iso, kind, assumed_tz?, reason?}`。"""
    tz = _default_tz(assume_tz)
    text = "" if value is None else str(value).strip()
    if not text:
        return {"iso": None, "kind": "empty"}

    assumed = False

    m = _ISO_RE.match(text)
    if m:
        year, month, day, hour, minute, second, zone = m.groups()
        if zone:
            try:
                tz = _tz(zone)
            except ValueError as exc:
                return {"iso": None, "kind": "unparsed", "reason": str(exc)}
        else:
            assumed = True
        dt = datetime(
            int(year), int(month), int(day),
            int(hour or 0), int(minute or 0), int(second or 0), tzinfo=tz,
        )
        return _ok(dt, assumed)

    for regex in (_SLASH_RE, _COMPACT_RE, _CN_RE):
        m = regex.match(text)
        if m:
            year, month, day = (int(g) for g in m.groups())
            return _ok(datetime(year, month, day, tzinfo=tz), True)

    m = _EN_RE.match(text)
    if m:
        day, mon, year = m.groups()
        month = _EN_MONTHS.get(mon[:3].lower())
        if month:
            return _ok(datetime(int(year), month, int(day), tzinfo=tz), True)

    m = _CN_MONTH_DAY_RE.match(text)
    if m:
        if default_year is None:
            return {
                "iso": None,
                "kind": "unparsed",
                "reason": "缺年份；需要调用方给 default_year（不猜）",
            }
        month, day = int(m.group(1)), int(m.group(2))
        return _ok(datetime(int(default_year), month, day, tzinfo=tz), True)

    if text in _REL_DAYS:
        if now is None:
            return {"iso": None, "kind": "relative_unresolved", "reason": "相对日期需要 now"}
        base = _as_datetime(now, tz)
        return _ok(base + timedelta(days=_REL_DAYS[text]), False)

    if text in {"刚刚", "just now"}:
        if now is None:
            return {"iso": None, "kind": "relative_unresolved", "reason": "相对时间需要 now"}
        return _ok(_as_datetime(now, tz), False)

    m = _REL_AGO_RE.match(text)
    if m:
        if now is None:
            return {"iso": None, "kind": "relative_unresolved", "reason": "相对时间需要 now"}
        amount, unit = int(m.group(1)), m.group(2)
        base = _as_datetime(now, tz)
        return _ok(base - timedelta(seconds=amount * _REL_UNITS[unit]), False)

    return {"iso": None, "kind": "unparsed", "reason": "不认识的格式（不猜）"}


def _as_datetime(value, tz):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=tz)
    parsed = parse(str(value), assume_tz="+00:00")
    if parsed["iso"]:
        return datetime.fromisoformat(parsed["iso"]).astimezone(tz)
    raise ValueError("now 无法解析")


def _ok(dt, assumed):
    result = {"iso": dt.isoformat(), "kind": "absolute", "epoch": int(dt.timestamp())}
    if assumed:
        result["assumed_tz"] = dt.isoformat()[-6:]
    return result


def handle(operation, payload):
    if operation == "transformer.transform":
        options = payload.get("options") or {}
        item = payload["record"]["data"]
        report = handle("process", {**options, "records": [item]})
        return {"data": report["records"][0]}

    if operation == "parse":
        return parse(
            payload.get("value"), now=payload.get("now"),
            assume_tz=payload.get("assume_tz", "+08:00"),
            default_year=payload.get("default_year"),
        )

    if operation == "process":
        items = payload.get("records") or payload.get("items") or []
        field = str(payload.get("field") or "date")
        target = str(payload.get("target_field") or "date_iso")
        options = {
            "now": payload.get("now"),
            "assume_tz": payload.get("assume_tz", "+08:00"),
            "default_year": payload.get("default_year"),
        }
        if not items:
            _default_tz(options["assume_tz"])
        out = []
        unparsed = 0
        for item in items:
            if not isinstance(item, dict):
                out.append(item)
                continue
            enriched = dict(item)
            parsed = parse(item.get(field), **options)
            enriched[target] = parsed["iso"]
            if parsed["iso"] is None:
                unparsed += 1
                enriched["_date_unparsed_reason"] = parsed.get("reason", parsed["kind"])
            out.append(enriched)
        return {"records": out, "count": len(out), "unparsed": unparsed}

    return {"operation": operation}
