"""robots 预检插件：给出「这批 URL 按 robots.txt 能不能抓」的确定性回答。

## 为什么需要

宿主的 EgressBroker 会拒绝违反 robots 的请求，但那是**逐请求**发生的：
一批 500 条 URL 跑到第 300 条才被拒，前面的请求已经发出去了。
准备阶段先做一次批量核对，能让用户**在抓之前**就知道有多少条会被拦、原因是什么。

## 判据（按 RFC 9309 的要点实现）

1. **最长匹配优先**：`/a/b` 比 `/a` 更具体，命中更长的那条；
2. **Allow 与 Disallow 同长时 Allow 优先**（RFC 9309 §2.2.2）；
3. **`*` 与 `$` 通配**：`*` 匹配任意串，`$` 锚定结尾；
4. **User-agent 分组**：先找精确匹配，再找 `*`；都不匹配则该 URL 允许；
5. **fail-closed 由调用方传入**：本插件**不猜**「拉不到 robots 时算什么」——
   没有 robots 文本就返回 `unknown`，让宿主按它自己的策略决定。

## 契约约束

运行于隔离沙箱子进程，**不能 import omnicrawler**；只用标准库；
**无网络 IO** —— robots.txt 的内容由调用方取好后传进来（保证可复现、可审计）。
"""

import re

PLUGIN_METADATA = {
    "name": "robots-preflight",
    "version": "1.0.1",
    "description": "批量核对 robots.txt 的 Allow/Disallow，逐条给出依据",
    "plugin_types": ["processor"],
    "permissions": [],
    "license": "MIT",
    "execution_mode": "subprocess",
    "dependencies": [],
}


def _parse_groups(text: str):
    """把 robots.txt 解析成 [(agents, rules, crawl_delay)]；rules 形如 (allow, pattern)。"""
    groups = []
    agents: list[str] = []
    rules: list = []
    delay = None

    def flush():
        nonlocal agents, rules, delay
        if agents:
            groups.append((tuple(agents), tuple(rules), delay))
        agents, rules, delay = [], [], None

    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key, value = key.strip().lower(), value.strip()

        if key == "user-agent":
            if rules or delay is not None:
                flush()
            agents.append(value.lower())
        elif key in {"allow", "disallow"}:
            if value:
                rules.append((key == "allow", value))
        elif key == "crawl-delay":
            try:
                delay = float(value)
            except ValueError:
                delay = None
        else:
            continue
    flush()
    return groups


def _compile(pattern: str):
    """robots 通配 → 正则。`*` = 任意串，`$` = 结尾锚定。"""
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = ".*".join(re.escape(piece) for piece in body.split("*"))
    return re.compile(regex + ("$" if anchored else ""), re.IGNORECASE)


def _match_len(pattern: str) -> int:
    # RFC 9309：按「模式长度」比较具体性（不含通配符也算长度）
    return len(pattern.rstrip("$"))


def _decide(path: str, rules):
    """返回 (allowed, matched_pattern, kind)。"""
    best = None  # (length, allow, pattern)
    for allow, pattern in rules:
        try:
            regex = _compile(pattern)
        except re.error:
            continue
        if not regex.match(path):
            continue
        length = _match_len(pattern)
        if best is None or length > best[0] or (length == best[0] and allow):
            best = (length, allow, pattern)
    if best is None:
        return True, "", "no_rule"
    return best[1], best[2], "allow" if best[1] else "disallow"


def check(urls, robots_text, *, user_agent="*"):
    groups = _parse_groups(robots_text or "")
    ua = (user_agent or "*").lower()

    chosen_rules = None
    chosen_delay = None
    for agents, rules, delay in groups:
        if ua in agents:
            chosen_rules, chosen_delay = rules, delay
            break
    if chosen_rules is None:
        for agents, rules, delay in groups:
            if "*" in agents:
                chosen_rules, chosen_delay = rules, delay
                break

    from urllib.parse import urlsplit

    results = []
    blocked = 0
    for raw in urls:
        text = "" if raw is None else str(raw).strip()
        if not text:
            results.append({"url": text, "allowed": None, "reason": "empty"})
            continue
        parts = urlsplit(text)
        path = parts.path or "/"
        if parts.query:
            path = f"{path}?{parts.query}"
        if chosen_rules is None:
            results.append({"url": text, "allowed": True, "reason": "no_group"})
            continue
        allowed, pattern, kind = _decide(path, chosen_rules)
        if not allowed:
            blocked += 1
        results.append({
            "url": text,
            "path": path,
            "allowed": allowed,
            "matched": pattern,
            "reason": kind,
        })
    return {
        "results": results,
        "blocked": blocked,
        "checked": len(results),
        "crawl_delay": chosen_delay,
        "applied_user_agent": ua if chosen_rules is not None else None,
    }


def handle(operation, payload):
    if operation == "processor.process":
        from base64 import b64decode
        from urllib.parse import urlsplit

        result = payload["result"]
        options = payload.get("options") or {}
        urls = options.get("urls")
        if not isinstance(urls, list) or not urls or not all(isinstance(url, str) for url in urls):
            raise ValueError("robots-preflight requires options.urls with absolute URLs")

        document_url = urlsplit(result["final_url"])
        robots_text = None
        if 200 <= result["status"] < 300:
            robots_text = b64decode(result["body_b64"], validate=True).decode("utf-8-sig")
        checks = []
        for url in urls:
            target = urlsplit(url)
            if (target.scheme, target.netloc) != (document_url.scheme, document_url.netloc):
                check_data = {"url": url, "allowed": None, "reason": "different_origin"}
            else:
                report = handle("check", {
                    "urls": [url], "robots_text": robots_text,
                    "user_agent": options.get("user_agent", "*"),
                })
                check_data = dict(report["results"][0])
                check_data["crawl_delay"] = report.get("crawl_delay")
            checks.append({
                "source_url": result["final_url"], "record_type": "robots_preflight", "data": check_data,
            })
        return {"records": checks}

    if operation == "check":
        urls = payload.get("urls") or []
        robots = payload.get("robots_text")
        if robots is None:
            # **不猜**：没有 robots 内容就明确说不知道，由宿主按自己的策略处理
            return {
                "results": [{"url": str(u), "allowed": None, "reason": "robots_unavailable"} for u in urls],
                "blocked": 0,
                "checked": len(urls),
                "status": "unknown",
            }
        return {**check(urls, robots, user_agent=payload.get("user_agent", "*")), "status": "ok"}

    return {"operation": operation}
