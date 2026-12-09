"""URL 规范化插件：把「同一个页面的多种写法」收敛成一个去重键。

## 为什么需要

同一篇内容在站内常有多种 URL 形态：

  /post/1            /post/1#comments      /post/1/?utm_source=x
  /Post/1            /post/1:80           /post/1?b=2&a=1

不去重的话，增量抓取会把同一页当成多条记录，**变更通知也就跟着变吵**。

## 判据（刻意保守，不做「猜」）

1. **只做确定性归一**：小写 scheme/host、去默认端口、去 fragment、
   排序 query 参数、去掉明确的营销键和 utm_ 参数族。
2. **不删有语义的参数**（如 `page`、`id`）—— 删了会把不同页面合并成一条。
3. **不解析相对路径**：没有 base 时会话里给的是绝对 URL；相对路径原样返回并标注
   `relative: true`，由调用方决定怎么补。
4. **不跟随重定向**：本插件无网络能力，也不该有。
5. **无来源不写伪空**：字段缺失、None、空串、**纯空白串**都算「无来源」，
   transformer 路径不新造 `_url_key` 列。

## 契约约束

运行于隔离沙箱子进程，**不能 import omnicrawler**；只用标准库；纯函数、无 IO。
"""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

PLUGIN_METADATA = {
    "name": "url-canonicalizer",
    "version": "1.0.3",
    "description": "URL 确定性归一（去 fragment/排序 query/去默认端口/去跟踪参数）",
    "plugin_types": ["transformer"],
    "permissions": [],
    "license": "MIT",
    "execution_mode": "subprocess",
    "dependencies": [],
}

#: 只对 utm_ 家族用前缀，其余明确的营销名精确匹配；保留 ref_id 等业务键。
#: 需要原封保留查询键（包括营销键）时，调用方可关闭 drop_tracking。
_TRACKING_PREFIXES = ("utm_",)
_TRACKING_KEYS = {"fbclid", "gclid", "mc_cid", "mc_eid", "_hsenc", "_hsmi", "spm", "scm"}

#: 默认端口：显式写出来与省略是同一目标，归一时去掉。
_DEFAULT_PORTS = {"http": "80", "https": "443", "ws": "80", "wss": "443"}


def _is_tracking(name: str) -> bool:
    lowered = name.lower()
    return lowered in _TRACKING_KEYS or lowered.startswith(_TRACKING_PREFIXES)


def canonicalize(url, *, drop_tracking=True, sort_query=True, keep_fragment=False):
    """把一条绝对 URL 归一；返回 `{url, key, parts}`。

    `key` 是可用于去重的规范串；无法解析时 `key` 为原串、`relative`/`invalid` 标记原因。
    """
    text = "" if url is None else str(url).strip()
    if not text:
        return {"url": "", "key": "", "invalid": True, "reason": "empty"}

    parts = urlsplit(text)
    if not parts.scheme and not parts.netloc:
        # 相对路径：**不猜 base**，原样返回并标注
        return {"url": text, "key": text, "relative": True}

    scheme = (parts.scheme or "").lower()
    host = (parts.hostname or "").lower()
    port = parts.port

    # urlsplit().hostname deliberately omits IPv6 brackets. Build once,
    # without userinfo, for both ordinary and non-default-port authorities.
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and _DEFAULT_PORTS.get(scheme) != str(port):
        netloc = f"{netloc}:{port}"

    pairs = parse_qsl(parts.query, keep_blank_values=True)
    if drop_tracking:
        pairs = [(k, v) for k, v in pairs if not _is_tracking(k)]
    if sort_query:
        pairs = sorted(pairs, key=lambda kv: (kv[0], kv[1]))
    query = urlencode(pairs, doseq=True)

    fragment = parts.fragment if keep_fragment else ""
    normalized = urlunsplit((scheme, netloc, parts.path or "/", query, fragment))
    return {
        "url": normalized,
        "key": normalized,
        "parts": {"scheme": scheme, "host": host, "port": port, "query_pairs": len(pairs)},
    }


def handle(operation, payload):
    if operation == "transformer.transform":
        options = payload.get("options") or {}
        record = payload["record"]
        item = record["data"]
        field = str(options.get("field") or "url")
        # The source URL belongs to the host record envelope; do not invent an
        # empty url column or overwrite a custom field when the item lacks one.
        # A whitespace-only value is not a source either: strip before testing
        # truthiness, otherwise canonicalize() returns an empty key and a
        # pseudo-empty _url_key column would be written.
        value = item.get(field)
        if not value or not str(value).strip():
            source = record.get("source_url") if field == "url" else None
            if not source:
                return {"data": dict(item)}
            computed = canonicalize(source, drop_tracking=options.get("drop_tracking", True),
                                    sort_query=options.get("sort_query", True),
                                    keep_fragment=options.get("keep_fragment", False))
            return {"data": {**item, "_url_key": computed["key"]}}
        report = handle("process", {**options, "records": [item]})
        return {"data": report["records"][0]}

    if operation == "process":
        items = payload.get("records") or payload.get("items") or []
        field = str(payload.get("field") or "url")
        drop_tracking = payload.get("drop_tracking", True)
        sort_query = payload.get("sort_query", True)
        keep_fragment = payload.get("keep_fragment", False)

        out = []
        seen = {}
        duplicates = 0
        for item in items:
            if not isinstance(item, dict):
                out.append(item)
                continue
            result = canonicalize(
                item.get(field), drop_tracking=drop_tracking,
                sort_query=sort_query, keep_fragment=keep_fragment,
            )
            enriched = dict(item)
            if payload.get("replace_source") is True:
                enriched[field] = result["url"]
            elif "@" in urlsplit(str(item.get(field) or "")).netloc:
                enriched[field] = result["url"]
            enriched["_url_key"] = result["key"]
            if result["key"] in seen:
                duplicates += 1
                enriched["_url_duplicate_of"] = seen[result["key"]]
            elif result["key"]:
                seen[result["key"]] = len(out)
            out.append(enriched)
        return {"records": out, "duplicates": duplicates, "unique": len(seen)}

    if operation == "canonicalize":
        return canonicalize(payload.get("url"), drop_tracking=payload.get("drop_tracking", True))

    return {"operation": operation}
