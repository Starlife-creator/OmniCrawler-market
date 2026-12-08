"""URL 规则引擎：用一张声明式规则表批量改写 URL（不是写死代码）。

## 为什么需要

真实采集里 URL 几乎总要"先修一下"：去掉 `?utm_*`、把 `/m/` 换成 `/www/`、
补上缺失的 scheme、把老路径 `/p/123` 映射到新路径 `/post/123`。

这些规则**每个站点都不一样**，写成代码就意味着每换一个站点改一次插件。
这个插件把规则变成**数据**：一串 `{match, replace, flags}` 或 `{host, rewrite}`。

## 判据

1. **顺序敏感、显式短路**：规则按声明顺序执行，`stop: true` 立即返回；
2. **正则编译失败会明确报错**，不静默跳过 —— 静默跳过会让"规则没生效"变成谜；
3. **改写只作用于字符串**，不做 URL 语法猜测；该有的语法归一交给
   `url-canonicalizer`（两者职责分开，避免一个插件里塞两套语义）；
4. 每步记录**改了哪条规则**，方便回答"为什么这个 URL 变成了那个"。

## 契约

隔离子进程；**不能 import omnicrawler**；标准库 `re`；无网络。
"""

import re

PLUGIN_METADATA = {'name': 'url-rules',
 'version': '1.0.1',
 'description': '声明式 URL 改写规则表（顺序执行/可短路/逐条追踪命中规则）',
 'plugin_types': ['transformer'],
 'permissions': [],
 'license': 'MIT',
 'execution_mode': 'subprocess',
 'dependencies': []}

_MAX_STEPS = 50


def _compile(rule, index):
    """编译一条规则；非法规则返回 (None, error)。"""
    if not isinstance(rule, dict):
        return None, f"规则 #{index} 不是对象"
    kind = str(rule.get("kind") or "regex")
    if kind == "regex":
        pattern = rule.get("match")
        if not isinstance(pattern, str) or not pattern:
            return None, f"规则 #{index} 缺 match"
        flags = 0
        for flag in rule.get("flags") or []:
            flag = str(flag).lower()
            if flag == "ignorecase":
                flags |= re.IGNORECASE
            elif flag == "multiline":
                flags |= re.MULTILINE
            elif flag == "dotall":
                flags |= re.DOTALL
            else:
                return None, f"规则 #{index} 有未知 flag: {flag}"
        try:
            compiled = re.compile(pattern, flags)
        except re.error as exc:
            return None, f"规则 #{index} 正则非法: {exc}"
        return {"kind": "regex", "pattern": compiled,
                "replace": str(rule.get("replace") or ""),
                "required": bool(rule.get("required")),
                "stop": bool(rule.get("stop"))}, None
    if kind == "prefix":
        old = rule.get("match")
        if not isinstance(old, str) or not old:
            return None, f"规则 #{index} 缺 match"
        return {"kind": "prefix", "pattern": old,
                "replace": str(rule.get("replace") or ""),
                "required": bool(rule.get("required")),
                "stop": bool(rule.get("stop"))}, None
    if kind == "suffix":
        old = rule.get("match")
        if not isinstance(old, str) or not old:
            return None, f"规则 #{index} 缺 match"
        return {"kind": "suffix", "pattern": old,
                "replace": str(rule.get("replace") or ""),
                "required": bool(rule.get("required")),
                "stop": bool(rule.get("stop"))}, None
    return None, f"规则 #{index} 的 kind 不支持: {kind}"


def apply_rules(url, rules):
    """按顺序应用规则。返回 `{url, hits, stopped, problems}`。"""
    text = "" if url is None else str(url)
    hits = []
    problems = []
    if not isinstance(rules, list):
        return {"url": text, "hits": [], "stopped": False,
                "problems": ["rules 必须是数组"]}

    for index, rule in enumerate(rules[:_MAX_STEPS]):
        compiled, error = _compile(rule, index)
        if compiled is None:
            problems.append(error)
            continue
        before = text
        if compiled["kind"] == "regex":
            text = compiled["pattern"].sub(compiled["replace"], text)
            matched = compiled["pattern"].search(before) is not None
        elif compiled["kind"] == "prefix":
            matched = before.startswith(compiled["pattern"])
            if matched:
                text = compiled["replace"] + before[len(compiled["pattern"]):]
        else:
            matched = before.endswith(compiled["pattern"])
            if matched:
                text = before[: len(before) - len(compiled["pattern"])] + compiled["replace"]

        if matched:
            hits.append({"index": index, "kind": compiled["kind"],
                         "before": before, "after": text})
            if compiled["stop"]:
                return {"url": text, "hits": hits, "stopped": True,
                        "problems": problems}
        elif compiled["required"]:
            problems.append(f"规则 #{index} 标记为 required 但未命中")

    if len(rules) > _MAX_STEPS:
        problems.append(f"规则超过 {_MAX_STEPS} 条，只应用了前 {_MAX_STEPS} 条")
    return {"url": text, "hits": hits, "stopped": False, "problems": problems}


def handle(operation, payload):
    if operation == "transformer.transform":
        data = payload["record"]["data"]
        options = payload.get("options", {})
        field = options.get("field", "url")
        if field not in data:
            return {"data": data}
        if not isinstance(data[field], str):
            raise ValueError("所选 URL 字段不是文本")
        result = apply_rules(data[field], options.get("rules", []))
        if result["problems"]:
            raise ValueError("URL 转换规则无效或未满足必选条件")
        return {"data": {**data, field: result["url"]}}
    rules = payload.get("rules") or []
    if operation in ("process",):
        items = payload.get("records") or payload.get("items") or []
        field = str(payload.get("field") or "url")
        out = []
        changed = 0
        problem_count = 0
        for item in items:
            if not isinstance(item, dict):
                out.append(item)
                continue
            result = apply_rules(item.get(field), rules)
            enriched = dict(item)
            enriched[field] = result["url"]
            if result["hits"]:
                changed += 1
                enriched["_url_rule_hits"] = [h["index"] for h in result["hits"]]
            if result["problems"]:
                problem_count += len(result["problems"])
                enriched["_url_rule_problems"] = result["problems"]
            out.append(enriched)
        return {"records": out, "changed": changed, "problems": problem_count}

    if operation == "apply":
        return apply_rules(payload.get("url"), rules)

    return {"operation": operation}
