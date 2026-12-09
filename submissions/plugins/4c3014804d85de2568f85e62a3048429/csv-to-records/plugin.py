"""CSV/TSV 转记录插件：把「下载到的表格文件内容」变成结构化记录。

## 为什么需要

CSV 看起来简单，但真实文件里到处都是坑：

- Excel 导出的 **UTF-8 BOM** 会让第一个列名变成 `\ufeff名称`；
- 字段里有**换行**（引号包起来的正文），逐行 `split` 会直接把表拆坏；
- 分隔符可能是逗号、分号或制表符；
- 行尾混用 CRLF/LF；
- 结尾有空行 / 列数与表头不符的行。

宿主的 CSV 导出侧已经处理了这些；这里是**导入侧**的对应实现。

## 判据（不猜）

1. 用标准库 `csv`（`QUOTE_MINIMAL` 语义），**不手写 split**；
2. 分隔符：显式给就用给的，否则**只在 `,` `;` `\t` 三者中嗅探**
   （不引入更多候选，避免把正文里的竖线当分隔符）；
3. 列数不符的行**不丢弃**，标出问题并放进 `problems` —— 用户能看见丢了什么；
4. 空行跳过且计数，不静默。

## 契约约束

运行于隔离沙箱子进程，**不能 import omnicrawler**；只用标准库；无 IO（内容由 payload 传入）。
"""

import csv
import io

PLUGIN_METADATA = {
    "name": "csv-to-records",
    "version": "1.0.5",
    "description": "稳健解析 CSV/TSV（BOM/引号内换行/分隔符嗅探），并报告逐行问题",
    "plugin_types": ["processor"],
    "record_batch_v1": ["csv-rows"],
    "required_capabilities": {"processor.record_batch": 1},
    "permissions": [],
    "license": "MIT",
    "execution_mode": "subprocess",
    "dependencies": [],
}

#: 嗅探候选。刻意只有三个：加更多会让「正文里的竖线」被误判成分隔符。
_CANDIDATES = (",", ";", "\t")


def _sniff(text: str) -> str:
    # Score logical CSV records, never physical lines or delimiter occurrences
    # within quoted cells. Explicit delimiter remains authoritative.
    best, best_score = ",", (0, 0.0, 0)
    for delimiter in _CANDIDATES:
        widths = []
        try:
            for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
                if not row or not any(cell.strip() for cell in row):
                    continue
                widths.append(len(row))
                if len(widths) >= 20:
                    break
        except csv.Error:
            continue
        if not widths or widths[0] < 2:
            continue
        score = (1, widths.count(widths[0]) / len(widths), widths[0])
        if score > best_score:
            best, best_score = delimiter, score
    return best


def to_records(text, *, delimiter=None, has_header=True):
    """CSV 文本 → `{records, fields, problems, skipped_blank, delimiter}`。"""
    raw = "" if text is None else str(text)
    # 去 BOM：Excel 导出的 UTF-8 文件几乎都带，留着会让第一个列名永不匹配
    raw = raw.lstrip("\ufeff")
    if not raw.strip():
        return {
            "records": [], "fields": [], "problems": [],
            "skipped_blank": 0, "delimiter": delimiter or ",",
        }

    chosen = delimiter or _sniff(raw)
    reader = csv.reader(io.StringIO(raw, newline=""), delimiter=chosen, strict=True)
    rows = []
    skipped_blank = 0
    try:
        for row in reader:
            if not row or all(not cell.strip() for cell in row):
                skipped_blank += 1
                continue
            rows.append(row)
    except csv.Error as exc:
        # After an unmatched quote there is no reliable next record boundary.
        raise ValueError(f"CSV 引号或字段格式无效（读取至第 {reader.line_num} 行）：{exc}") from exc

    if not rows:
        return {
            "records": [], "fields": [], "problems": [],
            "skipped_blank": skipped_blank, "delimiter": chosen,
        }

    if has_header:
        fields = [str(cell).strip() for cell in rows[0]]
        body = rows[1:]
    else:
        fields = [f"col_{i + 1}" for i in range(len(rows[0]))]
        body = rows

    if len(set(fields)) != len(fields):
        raise ValueError("CSV 存在重复列名")
    records = []
    problems = []
    extra_fields = []
    extra_index = 1
    for index, row in enumerate(body, start=1):
        if len(row) != len(fields):
            problems.append({
                "row": index,
                "reason": "column_count_mismatch",
                "expected": len(fields),
                "actual": len(row),
            })
            if len(row) > len(fields):
                surplus = len(row) - len(fields)
                while len(extra_fields) < surplus:
                    field = f"col_extra_{extra_index}"
                    extra_index += 1
                    if field not in fields:
                        extra_fields.append(field)
                records.append(dict(zip(fields + extra_fields, row, strict=False)))
                continue
            row = list(row) + [""] * (len(fields) - len(row))
        records.append(dict(zip(fields, row, strict=False)))

    return {
        "records": records,
        "fields": fields + extra_fields,
        "problems": problems,
        "skipped_blank": skipped_blank,
        "delimiter": chosen,
    }


def _record_batch(parsed, options, offer):
    if (not isinstance(offer, dict) or set(offer) != {"version", "dataset"}
            or type(offer["version"]) is not int or offer["version"] != 1 or offer["dataset"] != "csv-rows"):
        raise ValueError("不支持的 CSV 记录批次协议或数据集")
    field = options.get("batch_key")
    if not isinstance(field, str) or not field.strip() or field not in parsed["fields"]:
        raise ValueError("CSV 批次需要显式指定且必须存在的 batch_key 列")
    if parsed["problems"]:
        raise ValueError("CSV 批次中的数据行与表头列数不符")
    rows = []
    for row in parsed["records"]:
        key = row[field]
        if not key.strip() or not key.isprintable() or len(key.encode("utf-8")) > 128:
            raise ValueError("CSV 批次键为空或超出宿主可接受范围")
        # Preserve the original key and the complete row. The host owns identity,
        # duplicate/conflict detection, size limits and trusted lineage.
        rows.append({"key": key, "data": row})
    return {"record_batch": {"version": 1, "dataset": "csv-rows", "rows": rows}}


def handle(operation, payload):
    if operation == "processor.process":
        from base64 import b64decode

        result = payload["result"]
        options = payload.get("options") or {}
        body = b64decode(result["body_b64"], validate=True)
        text = body.decode(options.get("encoding") or "utf-8-sig")
        parsed = to_records(
            text, delimiter=options.get("delimiter"), has_header=options.get("has_header", True),
        )
        required_fields = options.get("required_fields") or []
        if required_fields:
            missing = set(required_fields) - set(parsed["fields"])
            if missing:
                raise ValueError("CSV 缺少必需列：" + ", ".join(sorted(missing)))
            if parsed["problems"]:
                raise ValueError("CSV 数据行的列数与表头不符")
        if "record_batch_offer" in payload:
            return _record_batch(parsed, options, payload["record_batch_offer"])
        records = [
            {"source_url": result["final_url"], "record_type": "csv_row", "data": row}
            for row in parsed["records"]
        ]
        if parsed["problems"]:
            records.append({
                "source_url": result["final_url"],
                "record_type": "csv_diagnostic",
                "data": {"problems": parsed["problems"]},
            })
        return {"records": records}

    if operation in {"process", "to_records"}:
        return to_records(
            payload.get("text") or payload.get("csv"),
            delimiter=payload.get("delimiter"),
            has_header=payload.get("has_header", True),
        )
    return {"operation": operation}
