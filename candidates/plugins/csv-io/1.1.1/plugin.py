"""CSV 导出/导入插件：**Excel 与命令行都能正确打开的中文 CSV**。

## 为什么需要（不只是「用标准库写的」这么简单）

标准库 `csv` 完全够用，但爬虫导出的 CSV 有两个真实坑：

### 坑 1：Excel 打开中文 CSV 是乱码

Excel（Windows 中文版）默认按 **GBK** 打开 `.csv`，而 Python 写出的是
UTF-8 无 BOM —— 于是「商品名称」变成「鍟嗗搧鍚嶇О」。

修法：**写 UTF-8 BOM**（`utf-8-sig`）。Excel 认 BOM，命令行工具也认。
这是「同一个文件既要给 Excel 又要给脚本用」的唯一解。

### 坑 2：字段里的换行/逗号/引号破坏结构

正文常含换行。手写 `",".join()` 会直接把表格拆坏。
标准库 `csv` 的 `QUOTE_MINIMAL` 会正确处理，但**前提是走它而不是手拼**。

### 坑 3：公式注入

以 `=`、`+`、`-`、`@` 开头的单元格会被 Excel 当公式执行。
恶意站点的标题写 `=HYPERLINK("http://evil","click")` 就能在用户打开时外联。
这里默认加前缀 `'` 转义（可用 `sanitize=False` 关掉）。

## 契约约束

运行于隔离沙箱子进程，**不能 import omnicrawler**；只用标准库。
纯函数、无 IO —— 返回文本，写文件由宿主负责。
"""
from __future__ import annotations

import csv
import io

import base64
import json


PLUGIN_METADATA = {'name': 'csv-io',
 'version': '1.1.1',
 'description': '导出/导入 CSV，UTF-8 BOM 兼容 Excel，并防公式注入',
 'plugin_types': ['exporter', 'processor'],
 'permissions': ['records:read', 'artifacts:write'],
 'license': 'MIT',
 'execution_mode': 'subprocess',
 'dependencies': [],
 'required_capabilities': {'records.page': '>=1',
                           'artifact.stream.open': '>=1',
                           'artifact.stream.write': '>=1',
                           'artifact.stream.commit': '>=1',
                           'artifact.stream.abort': '>=1'}}

#: 会被 Excel 当公式的起始字符。
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _sanitize_cell(value: object) -> str:
    """防公式注入：以公式字符开头的值前面加 `'`。"""
    text = "" if value is None else str(value)
    if text and text[0] in _FORMULA_PREFIXES:
        return "'" + text
    return text


def _collect_fieldnames(items: list[dict]) -> list[str]:
    """按**首次出现顺序**收集字段名（保持稳定，便于 diff）。"""
    seen: dict[str, None] = {}
    for item in items:
        # ★ 2026-11-27 修：上游可能混进 None / 非映射（某个提取器返回 null）。
        #   旧实现 `for key in item` 直接抛 TypeError: NoneType is not iterable，
        #   整个导出失败 —— 而正确行为是**跳过该条目**（写入侧本来也是这么做的）。
        if not isinstance(item, dict):
            continue
        for key in item:
            seen.setdefault(str(key), None)
    return list(seen)


def to_csv(
    items: list[dict],
    *,
    fields: list[str] | None = None,
    bom: bool = True,
    sanitize: bool = True,
) -> dict:
    """把记录列表转成 CSV 文本。

    返回 `{text, count, fields}`。`text` **包含 BOM**（当 `bom=True`）。
    """
    fieldnames = [str(f) for f in (fields or _collect_fieldnames(items))]
    if not fieldnames:
        return {"text": "", "count": 0, "fields": []}

    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\r\n"
    )
    writer.writeheader()
    count = 0
    for item in items or []:
        if not isinstance(item, dict):
            continue
        row = {
            key: (_sanitize_cell(item.get(key)) if sanitize else ("" if item.get(key) is None else str(item.get(key))))
            for key in fieldnames
        }
        writer.writerow(row)
        count += 1

    text = buffer.getvalue()
    if bom:
        # Excel 靠 BOM 判定 UTF-8；命令行工具（jq/python）也能正确跳过它。
        text = "\ufeff" + text
    return {"text": text, "count": count, "fields": fieldnames}


def from_csv(text: str) -> dict:
    """解析 CSV 文本，返回 `{items, fields}`。

    自动容忍 BOM（`utf-8-sig` 写出的文件读回来带 `\ufeff`）。
    """
    cleaned = (text or "").lstrip("\ufeff")
    if not cleaned.strip():
        return {"items": [], "fields": []}
    reader = csv.reader(io.StringIO(cleaned, newline=""), strict=True)
    fields = next(reader)
    if not fields or any(not key.strip() for key in fields) or len(set(fields)) != len(fields):
        raise ValueError("CSV 表头缺失或重复")
    rows = []
    for cells in reader:
        if not cells:
            continue
        if len(cells) != len(fields):
            raise ValueError(f"CSV 第 {reader.line_num} 行字段数不匹配")
        rows.append(dict(zip(fields, cells)))
    return {"items": rows, "fields": fields}


def handle(operation, payload):
    """契约 2 入口。"""
    if operation == "processor.process":
        result = payload["result"]
        body = base64.b64decode(result["body_b64"], validate=True).decode("utf-8-sig")
        return {"records": [{"source_url": result["final_url"], "record_type": "csv_row", "data": row}
                            for row in from_csv(body)["items"]]}
    if operation == "exporter.export":
        from omnicrawler_sdk import call

        options = payload.get("options", {})
        fields = options.get("fields")
        if fields is not None and (not isinstance(fields, list) or not fields or
                                   any(not isinstance(key, str) or not key for key in fields)
                                   or len(set(fields)) != len(fields)):
            raise ValueError("fields 须为非空且无重复的字段名列表")
        # With an explicit byte/row bound, materializing the union of fields is safe.
        rows, cursor, size = [], None, 0
        while True:
            page = call("records.page", {"limit": 100, **({"cursor": cursor} if cursor else {})})
            for record in page["records"]:
                row = record["data"]
                size += len(json.dumps(row, ensure_ascii=False).encode("utf-8"))
                if len(rows) >= 10000 or size > 8 * 1024 * 1024:
                    raise ValueError("CSV 单次导出最多 10000 条且数据不超过 8 MiB")
                rows.append(row)
            cursor = page["next_cursor"]
            if cursor is None:
                break
        out = to_csv(rows, fields=fields, bom=options.get("bom", True),
                     sanitize=options.get("sanitize", True))
        data = out["text"].encode("utf-8")
        ticket = call("artifact.stream.open", {"name": options.get("name") or "records.csv",
                                               "media_type": "text/csv; charset=utf-8"})["handle"]
        try:
            for i in range(0, len(data), 256 * 1024):
                call("artifact.stream.write", {"handle": ticket,
                     "content_b64": base64.b64encode(data[i:i + 256 * 1024]).decode("ascii")})
            artifact = call("artifact.stream.commit", {"handle": ticket})
        except Exception:
            call("artifact.stream.abort", {"handle": ticket})
            raise
        return {"count": out["count"], "artifact": artifact}
    config = payload.get("config") if isinstance(payload.get("config"), dict) else {}

    if operation == "exporter.csv":
        result = to_csv(
            payload.get("items") or [],
            fields=config.get("fields") or payload.get("fields"),
            bom=bool(config.get("bom", True)),
            sanitize=bool(config.get("sanitize", True)),
        )
        result["media_type"] = "text/csv; charset=utf-8"
        result["extension"] = "csv"
        result["summary"] = f"导出 {result['count']} 行 × {len(result['fields'])} 列"
        return result

    if operation == "processor.csv-parse":
        result = from_csv(payload.get("text") or "")
        result["summary"] = f"解析 {len(result['items'])} 行 × {len(result['fields'])} 列"
        return result

    return {"operation": operation}
