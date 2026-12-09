"""记录合并：把多来源的同一条记录合到一起（不是"后写的覆盖先写的"）。

## 为什么需要

同一个对象常从多处抓到：官网给名称，API 给结构化字段，社交页给联系电话。
简单 `dict.update()` 的后果是"谁最后写谁赢"—— 而最后写的往往是最不可靠的
那个来源（比如论坛签名档）。

## 判据

1. **字段级优先，不是记录级**：每个来源按 `trust` 排序，同一字段取最高优先级的
   **非空**值。空字符串 / None **不算有值**（否则一次抓到空页就会清掉好数据）；
2. **冲突必须可见**：同一字段多来源给出**不同**的值时，保留最高优先级的，
   同时把其余候选写进 `_conflicts` —— 静默择一是数据事故的温床；
3. **合并键支持多字段**（`key` 数组）；缺键的记录单独归到 `keyless`，
   **不猜**它们属于谁；
4. **不合并嵌套对象**（那是深合并，语义歧义大）。嵌套值按"整体"参与冲突判定。

## 契约

隔离子进程；**不能 import omnicrawler**；纯标准库；无副作用。
"""

PLUGIN_METADATA = {
    "name": "record-merge",
    "version": "1.1.1",
    "description": "多来源记录合并（字段级信任优先、冲突可见、空值不覆盖好数据）",
    "plugin_types": ["processor"],
    "permissions": [],
    "license": "MIT",
    "execution_mode": "subprocess",
    "dependencies": [],
}


def _is_present(value):
    """空字符串 / None / 空列表 视为"没有值" —— 不能覆盖已有好数据。"""
    if value is None:
        return False
    if isinstance(value, str) and not value.strip():
        return False
    if isinstance(value, (list, dict)) and not value:
        return False
    return True


def _same_value(left, right):
    """Compare JSON values, not Python's True == 1 (including nested fields)."""
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_same_value(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_same_value(a, b) for a, b in zip(left, right, strict=True))
    return left == right


def _key_of(item, key_fields):
    parts = []
    for field in key_fields:
        value = item.get(field)
        if value is None:
            return None
        text = str(value).strip().lower()
        if not text:
            return None
        parts.append(text)
    return tuple(parts)


def merge(batches, key_fields, trust=None):
    """`batches` 是 `[{source, records}]`，`trust` 是来源名优先级（高在前）。"""
    trust = list(trust or [])
    ordered = sorted(
        batches,
        key=lambda b: trust.index(b.get("source")) if b.get("source") in trust else len(trust),
    )

    merged = {}
    owners = {}
    keyless = []
    conflicts = []

    for batch in ordered:
        source = str(batch.get("source") or "unknown")
        for item in batch.get("records") or []:
            if not isinstance(item, dict):
                continue
            key = _key_of(item, key_fields)
            if key is None:
                keyless.append({"source": source, "record": item})
                continue
            if "_sources" in item or "_conflicts" in item:
                raise ValueError("来源记录与合并保留字段 _sources/_conflicts 冲突")
            if key not in merged:
                merged[key] = {k: v for k, v in item.items() if _is_present(v)}
                owners[key] = dict.fromkeys(merged[key], source)
                merged[key]["_sources"] = [source]
                continue
            target = merged[key]
            if source not in target["_sources"]:
                target["_sources"].append(source)
            for field, value in item.items():
                if not _is_present(value):
                    continue
                if field not in target:
                    target[field] = value
                    owners[key][field] = source
                elif not _same_value(target[field], value):
                    conflicts.append({
                        "key": list(key),
                        "field": field,
                        "kept": target[field],
                        "kept_from": owners[key][field],
                        "discarded": value,
                        "discarded_from": source,
                    })
                    target.setdefault("_conflicts", []).append({
                        "field": field, "kept_from": owners[key][field],
                        "discarded": value, "from": source,
                    })

    return {
        "records": list(merged.values()),
        "keyless": keyless,
        "conflicts": conflicts,
        "merged_count": len(merged),
        "conflict_count": len(conflicts),
    }


def handle(operation, payload):
    if operation == "processor.process":
        import json
        from base64 import b64decode

        result = payload["result"]
        options = payload.get("options") or {}
        keys = options.get("key")
        if not isinstance(keys, list) or not keys or not all(isinstance(k, str) and k for k in keys):
            raise ValueError("record-merge 需要 options.key 字段数组")
        document = json.loads(b64decode(result["body_b64"], validate=True))
        if isinstance(document, dict) and "batches" in document:
            batches = document["batches"]
            if not isinstance(batches, list) or not all(
                isinstance(b, dict) and isinstance(b.get("records"), list)
                and all(isinstance(r, dict) for r in b["records"]) for b in batches
            ):
                raise ValueError("batches 需要由具有 records 对象数组的批次组成")
            report = merge(batches, keys, options.get("trust"))
        else:
            records = document.get("records") if isinstance(document, dict) else document
            if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
                raise ValueError("record-merge 需要 JSON 记录数组或 {batches: [...]} 对象")
            report = handle("merge", {**options, "records": records})
        url = result["final_url"]
        rows = [{"source_url": url, "record_type": "merged_record", "data": r}
                for r in report["records"]]
        rows.extend({"source_url": url, "record_type": "keyless_record", "data": r}
                    for r in report["keyless"])
        return {"records": rows}
    if operation in ("merge", "process"):
        batches = payload.get("batches")
        if not isinstance(batches, list):
            # 也接受 records + 每个记录自带 _source
            records = payload.get("records") or payload.get("items") or []
            grouped = {}
            for item in records:
                if isinstance(item, dict):
                    grouped.setdefault(str(item.get("_source") or "unknown"), []).append(
                        {k: v for k, v in item.items() if k != "_source"}
                    )
            batches = [{"source": k, "records": v} for k, v in grouped.items()]

        key_fields = [k for k in (payload.get("key") or []) if isinstance(k, str)]
        if not key_fields:
            return {"records": payload.get("records") or [], "conflicts": [],
                    "problems": ["缺少 key（合并键字段数组）"]}

        result = merge(batches, key_fields, payload.get("trust") or [])
        return result

    return {"operation": operation}
