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

from tzdata import IANA_VERSION

PLUGIN_METADATA = {
    "name": "timezone-align",
    "version": "1.0.1",
    "description": "多来源时间统一到目标时区（不带时区的显式标注，绝不替你假设）",
    "plugin_types": ["processor", "transformer"],
    "permissions": [],
    "license": "MIT",
    "execution_mode": "subprocess",
    "dependencies": [{"name": "tzdata", "version": ">=2025.1", "license": "Apache-2.0"}],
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


def align(value, target_tz="UTC", source_tz=None, ambiguous=None):
    """把一条时间对齐到 `target_tz`。返回说明性字典。"""
    try:
        target = ZoneInfo(target_tz)
    except ZoneInfoNotFoundError:
        return {"input": value, "status": "error",
                "reason": f"未知目标时区: {target_tz}（附带 IANA 时区表 {IANA_VERSION}）"}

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
        possible = {}
        for fold in (0, 1):
            candidate = parsed.replace(tzinfo=source, fold=fold)
            utc = candidate.astimezone(timezone.utc)
            if utc.astimezone(source).replace(tzinfo=None) == parsed:
                possible[utc] = candidate
        if not possible:
            return {"input": value, "status": "nonexistent", "reason": "本地时间位于夏令时跳过的区间"}
        if len(possible) == 2 and ambiguous not in {"earlier", "later"}:
            return {"input": value, "status": "ambiguous", "reason": "本地时间重复，请显式选择 earlier 或 later"}
        instant = max(possible) if ambiguous == "later" else min(possible)
        aware = possible[instant]
    else:
        aware = parsed

    converted = aware.astimezone(target)
    return {
        "input": value,
        "status": "ok",
        "value": converted.isoformat(),
        "utc": converted.astimezone(timezone.utc).isoformat(),
        "offset": converted.strftime("%z"),
    }


def handle(operation, payload):
    if operation == "transformer.transform":
        record = payload["record"]
        result = handle("process", {**(payload.get("options") or {}), "records": [record["data"]]})
        return {"data": result["records"][0]}
    if operation == "processor.process":
        from base64 import b64decode
        import json

        result = payload["result"]
        data = json.loads(b64decode(result["body_b64"], validate=True))
        items = data if isinstance(data, list) else [data]
        if any(not isinstance(item, dict) for item in items):
            raise ValueError("时区处理需要 JSON 对象或对象数组")
        transformed = handle("process", {**(payload.get("options") or {}), "records": items})
        return {"records": [{"source_url": result["final_url"], "record_type": "timezone_row", "data": item}
                            for item in transformed["records"]]}
    if operation in ("align", "process"):
        target_tz = str(payload.get("target_tz") or "UTC")
        source_tz = payload.get("source_tz")
        ambiguous = payload.get("ambiguous")
        field = str(payload.get("field") or "published")

        if operation == "align":
            return align(payload.get("value"), target_tz=target_tz, source_tz=source_tz, ambiguous=ambiguous)

        items = payload.get("records") or payload.get("items") or []
        out = []
        counts = {}
        for item in items:
            if not isinstance(item, dict):
                out.append(item)
                continue
            result = align(item.get(field), target_tz=target_tz, source_tz=source_tz, ambiguous=ambiguous)
            counts[result["status"]] = counts.get(result["status"], 0) + 1
            enriched = dict(item)
            if result["status"] in ("ok", "date_only"):
                enriched[field] = result["value"]
            enriched["_time_status"] = result["status"]
            message = result.get("note") or result.get("reason")
            if message:
                enriched["_time_note"] = message
            out.append(enriched)
        return {"records": out, "by_status": counts, "target_tz": target_tz}

    return {"operation": operation}
