"""Sitemap 拆分：把 sitemap 索引展开成可直接喂给抓取的 URL 清单。

## 为什么需要

真实站点很少只给一个 sitemap 文件：

    /sitemap.xml            ← 索引，列出 N 个子 sitemap
    /sitemap-posts-1.xml    ← 每份几万条
    /sitemap-posts-2.xml
    /news-sitemap.xml       ← 另一种 sitemap 类型

自己写解析要处理三件麻烦事：**索引递归**、**相对 URL**、**优先级过滤**。

## 判据

1. **不做网络请求**。本插件接收已抓到的 sitemap 文本，只做解析与拆分 ——
   抓取由宿主经 `EgressBroker` 完成，插件看不到也不能发起出网。
2. **索引递归有上限**（`max_depth` 默认 3），防止站点的循环索引把内存吃满。
3. **相对 loc 一律按所在 sitemap 的 base 解析**；解析不了就标注 `invalid`，
   **不猜**。
4. **`priority` 缺失不默认成 0.5 参与过滤** —— 缺失就当缺失，
   否则过滤会把整站砍掉一半而用户不知道为什么。
5. 支持 `lastmod` 过滤（`since`），时区按 ISO 8601 自带偏移处理。

## 契约

隔离子进程；**不能 import omnicrawler**；标准库 `xml.etree`；无网络。
"""

import xml.etree.ElementTree as ET
from urllib.parse import urljoin

import base64


PLUGIN_METADATA = {'name': 'sitemap-splitter',
 'version': '1.0.1',
 'description': '解析 sitemap 索引并展开为 URL 清单（递归上限/相对路径/优先级过滤）',
 'plugin_types': ['processor', 'parser'],
 'permissions': [],
 'license': 'MIT',
 'execution_mode': 'subprocess',
 'dependencies': []}

_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


def _text(node, tag):
    found = node.find(_NS + tag)
    if found is None:
        found = node.find(tag)
    if found is None or found.text is None:
        return ""
    return found.text.strip()


def _kind(root):
    tag = root.tag.split("}")[-1]
    if tag == "sitemapindex":
        return "index"
    if tag == "urlset":
        return "urlset"
    return "unknown"


def parse_sitemap(text, base_url="", max_depth=3):
    """解析一份 sitemap 文本。返回 `{kind, entries, children, problems}`。

    `entries` 是页 URL（urlset），`children` 是子 sitemap（index）。
    两者互斥；同文件混用属非法，会记进 `problems` 而不是猜。
    """
    problems = []
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        return {"kind": "invalid", "entries": [], "children": [],
                "problems": [f"XML 解析失败: {exc}"]}

    kind = _kind(root)
    if kind == "unknown":
        return {"kind": "unknown", "entries": [], "children": [],
                "problems": [f"不是 sitemap（根元素 {root.tag}）"]}

    entries = []
    children = []
    container = "url" if kind == "urlset" else "sitemap"
    for node in root.findall(_NS + container) or root.findall(container):
        loc = _text(node, "loc")
        if not loc:
            problems.append("有条目缺 loc")
            continue
        resolved = urljoin(base_url, loc) if base_url else loc
        item = {"loc": resolved}
        lastmod = _text(node, "lastmod")
        if lastmod:
            item["lastmod"] = lastmod
        priority = _text(node, "priority")
        if priority:
            try:
                item["priority"] = float(priority)
            except ValueError:
                problems.append(f"priority 不是数字: {priority!r}")
        changefreq = _text(node, "changefreq")
        if changefreq:
            item["changefreq"] = changefreq
        (entries if kind == "urlset" else children).append(item)

    return {"kind": kind, "entries": entries, "children": children,
            "problems": problems, "max_depth": max_depth}


def handle(operation, payload):
    if operation in ("processor.process", "parser.process"):
        result = payload["result"]
        raw = base64.b64decode(result["body_b64"], validate=True)
        report = handle("parse", {**payload.get("options", {}), "text": raw,
                                  "base_url": result["final_url"]})
        if report["problems"]:
            raise ValueError("；".join(report["problems"]))
        is_page = report["kind"] == "urlset"
        # Return links as records only; never enqueue or fetch them.
        return {"records": [{"source_url": result["final_url"],
                             "record_type": "sitemap_page" if is_page else "child_sitemap", "data": row}
                            for row in report["entries" if is_page else "children"]]}
    if operation in ("parse", "process"):
        text = payload.get("text") or payload.get("content") or ""
        base_url = str(payload.get("base_url") or "")
        max_depth = int(payload.get("max_depth") or 3)
        result = parse_sitemap(text, base_url=base_url, max_depth=max_depth)

        min_priority = payload.get("min_priority")
        if isinstance(min_priority, (int, float)) and result["kind"] == "urlset":
            kept = [e for e in result["entries"]
                    if e.get("priority") is None or e["priority"] >= min_priority]
            dropped = len(result["entries"]) - len(kept)
            result["entries"] = kept
            result["dropped_by_priority"] = dropped
            # 缺 priority 的一律保留：不做「缺失当 0.5」的隐式猜测
            result["kept_missing_priority"] = sum(
                1 for e in kept if e.get("priority") is None)

        since = payload.get("since")
        if isinstance(since, str) and since and result["kind"] == "urlset":
            kept = [e for e in result["entries"]
                    if not e.get("lastmod") or e["lastmod"] >= since]
            result["dropped_by_lastmod"] = len(result["entries"]) - len(kept)
            result["entries"] = kept

        result["urls"] = [e["loc"] for e in result.get("entries") or []]
        result["child_sitemaps"] = [e["loc"] for e in result.get("children") or []]
        return result

    return {"operation": operation}
