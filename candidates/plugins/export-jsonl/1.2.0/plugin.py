"""JSONL 导出插件：把采集结果转成每行一条的 JSON Lines。

## 为什么需要

JSON Lines（`.jsonl`）是数据管道的通用交换格式：每行一条独立 JSON，
可以直接 `cat` 看、按行流式处理、被 `jq`/DuckDB/Spark 直接读，
正式导出器按分页读取、按块写入，不会为拼一个大数组而把所有结果同时驻留内存。

## 契约约束

* 运行于**隔离沙箱子进程**，**不能 import omnicrawler**；无第三方依赖。
* `exporter.export` 需要 `records:read` 和 `artifacts:write`；通过宿主代理读取本次运行记录、
  提交工件，插件不直接读写文件。离线文本预览 `exporter.jsonl` 才是列表进、字符串出的纯函数。
"""

PLUGIN_METADATA = {
    "name": "export-jsonl",
    "version": "1.2.0",
    "description": "把采集结果导出为 JSON Lines（每行一条独立 JSON）",
    "plugin_types": ["exporter"],
    "permissions": ["records:read", "artifacts:write"],
    "min_core_version": "1.3.0",
    "required_capabilities": {"records.page": 1, "artifact.stream.open": 1, "artifact.stream.write": 1,
                              "artifact.stream.commit": 1, "artifact.stream.abort": 1},
    "license": "MIT",
    "execution_mode": "subprocess",
    #: 门 3 要求显式声明（零依赖也要写 []），且必须与实测导入图互证。
    "dependencies": [],
}

#: 单行长度上限保护。超长的行在 JSONL 里几乎无法被下游工具解析，
#: 而且往往意味着上游抓到了整个 HTML 页面。默认 1 MiB。
DEFAULT_MAX_LINE_BYTES = 1024 * 1024


def _json_dumps(value) -> str:
    """序列化为紧凑 JSON。

    **不复用标准库的 `json` 是不可能的**（必须有它），但这里刻意用
    `ensure_ascii=False` —— 中文按原样输出，文件更小、可读性更好；
    下游按 UTF-8 读即可（JSONL 规范要求 UTF-8）。
    """
    import json

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def to_jsonl(items, max_line_bytes: int = DEFAULT_MAX_LINE_BYTES) -> dict:
    """把条目列表转成 JSONL 文本。

    返回 `{text, count, skipped}`：
    * `text` —— 完整的 JSONL 内容（每行一条，末尾带换行）；
    * `count` —— 实际写出的行数；
    * `skipped` —— 因超长而跳过的条目（**显式回报，不静默丢弃**）。
    """
    lines: list[str] = []
    skipped = 0
    for item in items or []:
        line = _json_dumps(item)
        if len(line.encode("utf-8")) > max_line_bytes:
            skipped += 1
            continue
        lines.append(line)
    text = "\n".join(lines)
    if text:
        text += "\n"
    return {"text": text, "count": len(lines), "skipped": skipped}


def _export(options):
    from base64 import b64encode
    from omnicrawler_sdk import call

    limit = int(options.get("max_line_bytes", DEFAULT_MAX_LINE_BYTES))
    if limit <= 0:
        raise ValueError("max_line_bytes 必须大于零")
    stream = call("artifact.stream.open", {"name": options.get("name") or "records.jsonl",
                                           "media_type": "application/x-ndjson"})["handle"]
    count, skipped, cursor = 0, 0, None
    chunk_size = 128 * 1024
    try:
        while True:
            args = {"limit": 100}
            if cursor:
                args["cursor"] = cursor
            page = call("records.page", args)
            buffer = bytearray()
            for record in page["records"]:
                line = _json_dumps(record["data"]).encode("utf-8")
                if len(line) > limit:
                    skipped += 1
                    continue
                buffer.extend(line + b"\n")
                while len(buffer) >= chunk_size:
                    call("artifact.stream.write", {"handle": stream,
                          "content_b64": b64encode(buffer[:chunk_size]).decode("ascii")})
                    del buffer[:chunk_size]
                count += 1
            if buffer:
                call("artifact.stream.write", {"handle": stream,
                      "content_b64": b64encode(buffer).decode("ascii")})
            cursor = page.get("next_cursor")
            if not cursor:
                break
        artifact = call("artifact.stream.commit", {"handle": stream})
    except Exception:
        # A failed write/commit may already have closed the handle.
        try:
            call("artifact.stream.abort", {"handle": stream})
        except Exception:
            pass
        raise
    return {"count": count, "skipped": skipped, "artifact": artifact}


def handle(operation, payload):
    """契约 2 入口。"""
    if operation == "exporter.export":
        return _export(payload.get("options") or {})
    if operation != "exporter.jsonl":
        return {"operation": operation}

    config = payload.get("config") if isinstance(payload.get("config"), dict) else {}
    raw_max = config.get("max_line_bytes") or payload.get("max_line_bytes")
    try:
        max_line_bytes = int(raw_max) if raw_max else DEFAULT_MAX_LINE_BYTES
    except (TypeError, ValueError):
        max_line_bytes = DEFAULT_MAX_LINE_BYTES
    if max_line_bytes <= 0:
        max_line_bytes = DEFAULT_MAX_LINE_BYTES

    result = to_jsonl(payload.get("items"), max_line_bytes=max_line_bytes)
    result["media_type"] = "application/x-ndjson"
    result["extension"] = "jsonl"
    return result
