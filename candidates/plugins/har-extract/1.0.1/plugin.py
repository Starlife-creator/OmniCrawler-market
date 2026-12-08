"""HAR 解析：从浏览器导出网络记录里取出"真正加载内容的请求"。

## 为什么需要

排查"为什么浏览器能看到、爬虫抓不到"时，用户会导出 HAR。但 HAR 里噪音极大：
一条页面往往有 80~300 条请求，其中大量是埋点、字体、favicon、预检 OPTIONS。

手工翻找既慢又容易漏掉那条真正的 XHR。这个插件把噪音按**可解释的判据**过掉。

## 判据（每条都可关闭，且会给理由）

1. **只要 XHR/Fetch**（`_resourceType`）—— 那是"页面自己取数据"的通道；
2. **剔除 OPTIONS**：那是 CORS 预检，没有内容；
3. **剔除 static 类型**（image/font/stylesheet/script）：它们几乎从不承载数据；
4. **状态码 2xx/3xx 之外单独标注**，不静默丢弃 —— 401/403 恰恰是排查线索；
5. **响应体可能不在 HAR 里**（`content.text` 缺失是正常的，导出时没勾"包含内容"），
   那种情况标注 `body_missing` 而不是返回空串。

## 契约

隔离子进程；**不能 import omnicrawler**；标准库 `json`；无网络。
"""

import json
from urllib.parse import urlsplit

import base64
import json


def _body(payload):
    result = payload["result"]
    return json.loads(base64.b64decode(result["body_b64"], validate=True)), result["final_url"]


PLUGIN_METADATA = {'name': 'har-extract',
 'version': '1.0.1',
 'description': '从 HAR 中提取数据型请求（XHR/Fetch、剔预检与静态资源、标注缺失响应体）',
 'plugin_types': ['processor', 'parser'],
 'permissions': [],
 'license': 'MIT',
 'execution_mode': 'subprocess',
 'dependencies': []}

_STATIC_TYPES = {"image", "font", "stylesheet", "script", "media", "manifest"}


def _resource_type(entry):
    for key in ("_resourceType", "resourceType"):
        value = entry.get(key)
        if isinstance(value, str) and value:
            return value.lower()
    return ""


def _status_ok(status):
    return isinstance(status, int) and 200 <= status < 400


def extract(har, resource_types=None, include_static=False):
    """从 HAR 对象里提取候选请求，返回 `{requests, skipped, problems}`。"""
    problems = []
    log = har.get("log") if isinstance(har, dict) else None
    if not isinstance(log, dict):
        return {"requests": [], "skipped": {}, "problems": ["不是 HAR（缺 log）"]}

    entries = log.get("entries")
    if not isinstance(entries, list):
        return {"requests": [], "skipped": {}, "problems": ["HAR 缺 log.entries"]}

    wanted = {t.lower() for t in resource_types} if resource_types else {"xhr", "fetch"}
    requests = []
    skipped = {}

    def bump(reason):
        skipped[reason] = skipped.get(reason, 0) + 1

    for entry in entries:
        if not isinstance(entry, dict):
            bump("not-an-entry")
            continue
        request = entry.get("request") or {}
        method = str(request.get("method") or "GET").upper()
        url = str(request.get("url") or "")
        rtype = _resource_type(entry)

        if method == "OPTIONS":
            bump("preflight-options")
            continue
        if rtype and rtype not in wanted and not (include_static and rtype in _STATIC_TYPES):
            bump(f"resource-type:{rtype}")
            continue
        if not url:
            bump("no-url")
            continue

        response = entry.get("response") or {}
        content = response.get("content") or {}
        body = content.get("text")
        item = {
            "url": url,
            "method": method,
            "status": response.get("status"),
            "mime": content.get("mimeType") or "",
            "resource_type": rtype or "unknown",
            "host": urlsplit(url).hostname or "",
            "started": entry.get("startedDateTime"),
            "time_ms": entry.get("time"),
        }
        if isinstance(body, str):
            item["body"] = body
            if content.get("encoding") == "base64":
                item["body_base64"] = True
        else:
            item["body_missing"] = True
        if not _status_ok(response.get("status")):
            item["status_flag"] = "non-2xx"
        requests.append(item)

    if not entries:
        problems.append("HAR 里没有任何 entries（导出时可能没开始记录）")
    return {"requests": requests, "skipped": skipped, "problems": problems}


def handle(operation, payload):
    if operation in ("processor.process", "parser.process"):
        har, source = _body(payload)
        if not isinstance(har, dict) or not isinstance(har.get("log"), dict) or not isinstance(har["log"].get("entries"), list):
            raise ValueError("HAR 缺少 log.entries 数组")
        options = payload.get("options", {})
        report = extract(har, resource_types=options.get("resource_types"),
                         include_static=options.get("include_static") is True)
        # These are metadata records for an offline diagnostic, never follow-up requests.
        allowed = ("method", "status", "resource_type", "time_ms")
        return {"records": [{"source_url": source, "record_type": "har_metadata",
                             "data": {k: row[k] for k in allowed}} for row in report["requests"]]}
    if operation in ("parse", "process"):
        raw = payload.get("har") or payload.get("content") or payload.get("text")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError as exc:
                return {"requests": [], "problems": [f"HAR 不是合法 JSON: {exc}"]}
        result = extract(
            raw,
            resource_types=payload.get("resource_types"),
            include_static=bool(payload.get("include_static")),
        )
        # 给出「最可能是数据接口」的排序建议：非 2xx 的排后面但保留
        result["candidates"] = sorted(
            (r for r in result["requests"] if not r.get("body_missing")),
            key=lambda r: (r.get("status_flag") is not None, r.get("host") or ""),
        )
        result["total_entries"] = len((raw or {}).get("log", {}).get("entries") or [])
        return result
    return {"operation": operation}
