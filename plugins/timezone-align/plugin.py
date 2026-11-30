"""时区对齐：把多来源的时间统一到同一时区，并标注"这条时间到底有没有时区"。

## 为什么需要

跨站点合并数据时最隐蔽的错误是"差 8 小时还没人发现"：

- 有的源给 `2026-11-30T10:00:00Z`（带时区）；
- 有的给 `2026-11-30 10:00:00`（**不带**，那是当地时间）；
- 有的给 `2026-11-30`（只有日期）。

把第二、三种当 UTC 处理，数据就整体偏移了。而这类错误**不会报错**，
只会在几个月后有人发现"凌晨三点发帖"很奇怪。

## 判据

1. **绝不替用户假设源时区**：不带时区的时间必须由 `source_tz` 显式给出，
   否则标 `naive` 并**原样保留**，不转换；
2. 输出**始终带偏移**（`+08:00` 形式），不用 `Z` 也不用裸时间 ——
   让人一眼看出这是绝对时刻；
3. 只有日期的值标 `date_only`，转换时不补 `00:00`（补了就是编造）；
4. `zoneinfo` 来自标准库；**未知时区名直接报错**，不退回 UTC。

## 契约

隔离子进程；**不能 import omnicrawler**；标准库 `datetime`/`zoneinfo`；无网络。
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PLUGIN_METADATA = {
    "name": "timezone-align",
    "version": "1.0.0",
    "description": "多来源时间统一到目标时区（不带时区的显式标注，绝不替你假设）",
    "plugin_types": ["processor", "transformer"],
    "permissions": [],
    "license": "MIT",
    "execution_mode": "subprocess",
    "dependencies": [],
}


def _parse(value):
    """返回 (datetime|None, kind)。kind ∈ ok / date_only / naive / invalid。"""
    text = "" if value is None else str(value).strip()
    if not text:
        return None, "invalid"
    candidate = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None, "invalid"
    if parsed.tzinfo is None:
        # 只有日期（midnight 且原串无时间部分）→ 单独标注
        if "T" not in text and " " not in text and len(text) <= 10:
            return parsed, "date_only"
        return parsed, "naive"
    return parsed, "ok"


def align(value, target_tz="UTC", source_tz=None):
    """把一条时间对齐到 `target_tz`。返回说明性字典。"""
    try:
        target = ZoneInfo(target_tz)
    except ZoneInfoNotFoundError:
        return {"input": value, "status": "error",
                "reason": f"未知目标时区: {target_tz}"}

    parsed, kind = _parse(value)
    if parsed is None:
        return {"input": value, "status": "invalid", "reason": "无法解析为 ISO 8601"}

    if kind == "date_only":
        return {"input": value, "status": "date_only",
                "value": parsed.date().isoformat(),
                "note": "只有日期，未补时刻（补时刻等于编造）"}

    if kind == "naive":
        if not source_tz:
            return {"input": value, "status": "naive",
                    "value": parsed.isoformat(),
                    "note": "不带时区且未提供 source_tz —— 未转换，原样保留"}
        try:
            source = ZoneInfo(str(source_tz))
        except ZoneInfoNotFoundError:
            return {"input": value, "status": "error",
                    "reason": f"未知源时区: {source_tz}"}
        aware = parsed.replace(tzinfo=source)
    else:
        aware = parsed

    converted = aware.astimezone(target)
    return {
        "input": value,
        "status": "ok",
        "value": converted.isoformat(timespec="seconds"),
        "utc": converted.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "offset": converted.strftime("%z"),
    }


def handle(operation, payload):
    if operation in ("align", "process"):
        target_tz = str(payload.get("target_tz") or "UTC")
        source_tz = payload.get("source_tz")
        field = str(payload.get("field") or "published")

        if operation == "align":
            return align(payload.get("value"), target_tz=target_tz, source_tz=source_tz)

        items = payload.get("records") or payload.get("items") or []
        out = []
        counts = {}
        for item in items:
            if not isinstance(item, dict):
                out.append(item)
                continue
            result = align(item.get(field), target_tz=target_tz, source_tz=source_tz)
            counts[result["status"]] = counts.get(result["status"], 0) + 1
            enriched = dict(item)
            if result["status"] in ("ok", "date_only"):
                enriched[field] = result["value"]
            enriched["_time_status"] = result["status"]
            if result.get("note"):
                enriched["_time_note"] = result["note"]
            out.append(enriched)
        return {"records": out, "by_status": counts, "target_tz": target_tz}

    return {"operation": operation}
