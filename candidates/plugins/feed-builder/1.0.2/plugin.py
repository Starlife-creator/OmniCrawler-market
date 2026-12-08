"""Feed 构建：把采集结果转成合规的 RSS 2.0 / Atom / JSON Feed。

## 为什么需要

把抓取结果交回给用户的阅读器，比自己做个页面更省事 —— 阅读器已经解决了
"标为已读、按分类、搜索"这些。但三种 feed 格式的**必填项各不相同**，
漏一个字段阅读器就整份拒收，且各家报错信息极不友好。

## 判据

1. **三种格式都按规范填必填项**：
   - RSS 2.0：`title` / `link` / `description`（channel 与 item 各一套）；
   - Atom：`id` / `title` / `updated`，条目还需 `id`——**缺 id 是最常见的
     "阅读器不显示" 原因**；
   - JSON Feed 1.1：`version` / `title` / `items[].id`。
2. **缺必填项时明确报错并指出缺哪个**，不静默补 `""`（补空串会让 feed
   校验通过但内容坏掉）；
3. **时间统一按 RFC 3339**（Atom 与 JSON Feed 的要求）；RSS 用 RFC 822。
   不把运行时钟当作条目发布时间。无效的可选时间省略并告警；
4. **HTML 必须转义**（`&` / `<` / `>`），否则一个含 `<` 的标题就毁掉整个 feed。

## 契约

隔离子进程；**不能 import omnicrawler**；标准库 `xml.sax.saxutils`；无网络。
"""

from datetime import datetime, timezone
from xml.sax.saxutils import escape, quoteattr

PLUGIN_METADATA = {
    "name": "feed-builder",
    "version": "1.0.2",
    "description": "把记录构建成 RSS 2.0 / Atom / JSON Feed（必填项校验、时间按各自 RFC）",
    "plugin_types": ["exporter", "processor"],
    "permissions": ["records:read", "artifacts:write"],
    "license": "MIT",
    "execution_mode": "subprocess",
    "dependencies": [],
}


def _instant(value):
    if not isinstance(value, str):
        raise ValueError("需要带时区的 ISO 8601 时间")
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("缺少 UTC 偏移")
    return parsed.astimezone(timezone.utc)


def _rfc3339(when):
    return when.isoformat().replace("+00:00", "Z")


def _rfc822(when):
    from email.utils import format_datetime
    return format_datetime(when)


def _prepare_dates(records, warnings, assume_utc):
    result = []
    for idx, record in enumerate(records):
        row = dict(record)
        if not row.get("link") and row.get("url"):
            row["link"] = row["url"]
        for key, alias, gmt in (("published", "published_at", "published_gmt"),
                                ("updated", "modified_at", "modified_gmt")):
            # WordPress date_gmt is UTC by definition even when its serialized
            # value lacks a suffix. Other naive source times are not implicitly UTC.
            explicit_gmt = not row.get(key) and bool(row.get(gmt))
            raw = row.get(key) or row.get(gmt) or row.get(alias)
            if raw is None or raw == "":
                row.pop(key, None)
                continue
            try:
                if (assume_utc or explicit_gmt) and isinstance(raw, str):
                    when = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
                    if when.tzinfo is None:
                        raw = when.replace(tzinfo=timezone.utc).isoformat()
                row[key] = _instant(raw)
            except (TypeError, ValueError, OverflowError):
                warnings.append(f"记录[{idx}].{key} 缺少时区或无效，已省略")
                row.pop(key, None)
        result.append(row)
    return result


def _require(mapping, fields, where, problems):
    for field in fields:
        if not str(mapping.get(field) or "").strip():
            problems.append(f"{where} 缺必填字段 {field}")


def build_rss(channel, records):
    problems = []
    _require(channel, ("title", "link", "description"), "channel", problems)
    items = []
    for index, record in enumerate(records):
        where = f"item[{index}]"
        _require(record, ("title",), where, problems)
        link = str(record.get("link") or "")
        if not link:
            problems.append(f"{where} 缺必填字段 link")
        parts = ["    <item>",
                 f"      <title>{escape(str(record.get('title') or ''))}</title>",
                 f"      <link>{escape(link)}</link>",
                 f"      <guid isPermaLink=\"{'true' if link else 'false'}\">"
                 f"{escape(str(record.get('id') or link))}</guid>"]
        description = record.get("summary") or record.get("description")
        parts.append(f"      <description>{escape(str(description or ''))}</description>")
        published = record.get("published")
        if published:
            parts.append(f"      <pubDate>{_rfc822(published)}</pubDate>")
        parts.append("    </item>")
        items.append("\n".join(parts))

    header = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0"><channel>',
        f"  <title>{escape(str(channel.get('title')))}</title>",
        f"  <link>{escape(str(channel.get('link')))}</link>",
        f"  <description>{escape(str(channel.get('description')))}</description>",
        f"  <lastBuildDate>{_rfc822(datetime.now(timezone.utc))}</lastBuildDate>",
        f"  <generator>OmniCrawler feed-builder</generator>",
    ]
    return "\n".join(header + items + ["</channel></rss>", ""]), problems


def build_atom(channel, records):
    problems = []
    _require(channel, ("title", "id"), "feed", problems)
    try:
        feed_updated = _rfc3339(_instant(channel["updated"]) if channel.get("updated")
                                else datetime.now(timezone.utc))
    except (ValueError, TypeError, OverflowError):
        return "", ["feed.updated 需要带时区的有效时间"]
    entries = []
    for index, record in enumerate(records):
        where = f"entry[{index}]"
        _require(record, ("title",), where, problems)
        entry_id = record.get("id") or record.get("link")
        if not entry_id:
            # Atom 里缺 id 的条目很多阅读器直接不显示 —— 必须显式报出来
            problems.append(f"{where} 缺 id（Atom 要求每条有唯一 id，缺了阅读器会不显示）")
        link = str(record.get("link") or "")
        when = record.get("updated") or record.get("published")
        if when is None:
            problems.append(f"{where} 缺可验证的 updated 或 published 时间")
            continue
        parts = ["  <entry>",
                 f"    <id>{escape(str(entry_id or ''))}</id>",
                 f"    <title>{escape(str(record.get('title') or ''))}</title>",
                 f"    <updated>{_rfc3339(when)}</updated>"]
        if link:
            parts.append(f"    <link href={quoteattr(link)}/>")
        summary = record.get("summary") or record.get("description")
        if summary:
            parts.append(f"    <summary>{escape(str(summary))}</summary>")
        parts.append("  </entry>")
        entries.append("\n".join(parts))

    header = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        f"  <title>{escape(str(channel.get('title')))}</title>",
        f"  <id>{escape(str(channel.get('id')))}</id>",
        f"  <updated>{feed_updated}</updated>",
    ]
    if channel.get("link"):
        header.append(f"  <link href={quoteattr(str(channel.get('link')))}/>")
    return "\n".join(header + entries + ["</feed>", ""]), problems


def build_json_feed(channel, records):
    problems = []
    _require(channel, ("title",), "feed", problems)
    items = []
    for index, record in enumerate(records):
        where = f"items[{index}]"
        item_id = record.get("id") or record.get("link")
        if not item_id:
            problems.append(f"{where} 缺 id（JSON Feed 要求 items[].id）")
        item = {"id": str(item_id or "")}
        if record.get("link"):
            item["url"] = str(record["link"])
            item["external_url"] = str(record["link"])
        if record.get("title"):
            item["title"] = str(record["title"])
        if record.get("summary") or record.get("description"):
            item["summary"] = str(record.get("summary") or record.get("description"))
        published = record.get("published")
        if published:
            item["date_published"] = _rfc3339(published)
        if record.get("updated"):
            item["date_modified"] = _rfc3339(record["updated"])
        for key in ("content_text", "content_html"):
            value = record.get(key)
            if isinstance(value, str) and value.strip():
                item[key] = value
        if not (item.get("content_text") or item.get("content_html")):
            problems.append(f"{where} 缺正文（需提供 content_text 或 content_html）")
        items.append(item)

    if problems:
        return "", problems

    payload = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": str(channel.get("title") or ""),
        "home_page_url": str(channel.get("link") or ""),
        "feed_url": str(channel.get("feed_url") or ""),
        "items": items,
    }
    import json as _json
    return _json.dumps(payload, ensure_ascii=False, indent=2) + "\n", problems


def _normalise_channel(channel):
    """把 channel 归成 dict。

    ★ 2026-11-30 修：此前直接 `payload.get("channel") or {}` —— 传了字符串
    （如 `"channel": "x"`）时得到的是 `str`，随后 `channel.get(...)`
    抛 `AttributeError: 'str' object has no attribute 'get'`。
    插件是子进程，崩溃在宿主看来只是"执行失败"，排查成本很高 ——
    输入不合规应当**明确报错**而不是抛栈。
    """
    if isinstance(channel, dict):
        return channel, None
    if channel is None:
        return {}, None
    return {}, f"channel 必须是对象，收到 {type(channel).__name__}"


def _normalise_records(records):
    """把 records 归成 list[dict]，跳过并统计非法项。

    同理：传字符串 / 含 None 的列表都会让后续 `record.get` 崩。
    非法项**不静默丢弃** —— 计入 dropped 并给出原因。
    """
    if not isinstance(records, list):
        return [], f"records 必须是数组，收到 {type(records).__name__}"
    good = [r for r in records if isinstance(r, dict)]
    dropped = len(records) - len(good)
    return good, (f"跳过 {dropped} 条非对象记录" if dropped else None)


def handle(operation, payload):
    if operation == "processor.process":
        from base64 import b64decode
        import json

        result = payload["result"]
        records = json.loads(b64decode(result["body_b64"], validate=True))
        if not isinstance(records, list):
            raise ValueError("Feed 数据需要 JSON 对象数组")
        feed = handle("build", {**(payload.get("options") or {}), "records": records})
        if not feed["content"] or feed["problems"]:
            raise ValueError("; ".join(feed["problems"]) or "无法生成 Feed")
        return {"records": [{"source_url": result["final_url"], "record_type": "feed", "data": feed}]}
    if operation == "exporter.export":
        return _export(payload.get("options") or {})
    if operation in ("build", "process"):
        fmt = str(payload.get("format") or "rss").lower()
        channel, channel_problem = _normalise_channel(payload.get("channel"))
        records, records_problem = _normalise_records(
            payload.get("records") or payload.get("items") or []
        )
        input_problems = [p for p in (channel_problem, records_problem) if p]
        builder = {"rss": build_rss, "atom": build_atom, "json": build_json_feed,
                   "jsonfeed": build_json_feed}.get(fmt)
        if builder is None:
            return {"format": fmt, "content": "", "count": 0,
                    "problems": input_problems
                    + [f"不支持的 feed 格式: {fmt}（可选 rss/atom/json）"]}
        warnings = []
        rows = _prepare_dates(records, warnings, payload.get("assume_utc") is True)
        content, problems = builder(channel, rows)
        if problems:
            content = ""
        return {"format": fmt, "content": content, "count": len(records) if content else 0,
                "problems": input_problems + problems, "warnings": warnings}
    return {"operation": operation}


def _export(options):
    from base64 import b64encode
    import json
    from omnicrawler_sdk import call

    rows, cursor, total_bytes = [], None, 0
    while True:
        page = call("records.page", {"limit": 100, **({"cursor": cursor} if cursor else {})})
        for record in page["records"]:
            data = record["data"]
            total_bytes += len(json.dumps(data, ensure_ascii=False).encode("utf-8"))
            if len(rows) >= 10_000 or total_bytes > 8 * 1024 * 1024:
                raise ValueError("Feed 单次导出最多 10000 条且原始数据不超过 8 MiB")
            rows.append(data)
        cursor = page.get("next_cursor")
        if not cursor:
            break

    feed = handle("build", {**options, "records": rows})
    if not feed["content"] or feed["problems"]:
        raise ValueError("; ".join(feed["problems"]) or "无法生成 Feed")
    fmt = feed["format"]
    suffix, media_type = {
        "rss": ("rss.xml", "application/rss+xml"),
        "atom": ("atom.xml", "application/atom+xml"),
        "json": ("json", "application/feed+json"),
        "jsonfeed": ("json", "application/feed+json"),
    }[fmt]
    name = options.get("name") or f"feed.{suffix}"
    content = feed["content"].encode("utf-8")
    stream = call("artifact.stream.open", {"name": name, "media_type": media_type})
    handle_id = stream["handle"]
    for offset in range(0, len(content), 256 * 1024):
        chunk = content[offset:offset + 256 * 1024]
        call("artifact.stream.write", {"handle": handle_id, "content_b64": b64encode(chunk).decode("ascii")})
    artifact = call("artifact.stream.commit", {"handle": handle_id})
    return {"count": feed["count"], "format": fmt, "artifact": artifact, "warnings": feed.get("warnings", [])}
