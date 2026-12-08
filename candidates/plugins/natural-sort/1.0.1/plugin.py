"""自然排序：按"人读起来"的顺序排列带数字的字符串。

## 为什么需要

采集结果里大量是这种键：`第2章`、`第10章`、`item9`、`item10`、`v1.9.0`。
按字典序排出来的顺序是：

    item10, item2, item9      ← 明显反直觉

而人是按 **数字段当数值比较** 来读的。这个插件做这件事。

## 判据

1. **数字段按数值比较，非数字段按小写字符串比较**；
2. **前导零视为同一数值**（`v01` 与 `v1` 数值相等），但**保持输入顺序稳定** ——
   相等时不重排，避免"看起来随机跳"；
3. **不解析版本号语义**（`1.10` vs `1.9` 按数字段比较即得 `1.9 < 1.10`，
   这正是直觉顺序；预发布标签如 `1.0.0-rc1` 只按字面段处理，**不猜 semver**）；
4. 排序键支持**多列**（先按 col_a，再按 col_b）；
5. **不做本地化排序**（那是 `locale.strxfrm` 的事，平台相关，这里刻意不做）。

## 契约

隔离子进程；**不能 import omnicrawler**；标准库 `re`；无网络。
"""

import re

import base64
import json


def _body(payload):
    result = payload["result"]
    return json.loads(base64.b64decode(result["body_b64"], validate=True)), result["final_url"]


def _rows(value):
    rows = value["items"] if isinstance(value, dict) and "items" in value else value
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("输入须为 JSON 对象数组或含 items 数组的对象")
    return rows


PLUGIN_METADATA = {'name': 'natural-sort',
 'version': '1.0.1',
 'description': '自然排序（数字段按数值比较，支持多列与升降序）',
 'plugin_types': ['processor'],
 'permissions': [],
 'license': 'MIT',
 'execution_mode': 'subprocess',
 'dependencies': []}

_SPLIT = re.compile(r"(\d+)")


def natural_key(text):
    """把字符串切成 (类型标记, 值) 元组序列，便于跨类型比较。

    `0` 标记数字段、`1` 标记文本段 —— 混合类型直接比较在 Python 3 会 TypeError，
    必须带类型标记。
    """
    value = "" if text is None else str(text)
    parts = []
    for chunk in _SPLIT.split(value):
        if not chunk:
            continue
        if chunk.isdigit():
            parts.append((0, int(chunk)))
        else:
            parts.append((1, chunk.lower()))
    return tuple(parts)


def sort_records(records, columns=None, reverse=False, field="title"):
    """按自然序排序。`columns` 为空时用 single `field`。"""
    cols = [c for c in (columns or []) if isinstance(c, str)] or [field]

    def key_of(item):
        if not isinstance(item, dict):
            return natural_key(item)
        return tuple(natural_key(item.get(col)) for col in cols)

    # 稳定排序：相等元素保持原顺序（前导零场景不跳变）
    return sorted(records, key=key_of, reverse=bool(reverse))


def handle(operation, payload):
    if operation == "processor.process":
        value, url = _body(payload)
        options = payload.get("options", {})
        result = sort_records(_rows(value), columns=options.get("columns"),
                              field=options.get("field", "title"), reverse=options.get("reverse") is True)
        return {"records": [{"source_url": url, "record_type": "sorted_row", "data": row} for row in result]}
    if operation in ("sort", "process"):
        records = payload.get("records") or payload.get("items") or []
        columns = payload.get("columns")
        field = str(payload.get("field") or "title")
        reverse = bool(payload.get("reverse"))
        ordered = sort_records(records, columns=columns, reverse=reverse, field=field)
        return {"records": ordered, "count": len(ordered),
                "columns": [c for c in (columns or []) if isinstance(c, str)] or [field],
                "reverse": reverse}

    if operation == "key":
        return {"key": list(natural_key(payload.get("text")))}

    return {"operation": operation}
