"""XML 转记录：把 XML 文档按"声明式映射"摊平成记录列表。

## 为什么需要

大量老系统（政务、图书馆、ERP、SOAP 服务）只吐 XML。抓回来后要做的事几乎一样：
**找到重复的条目节点，把子节点和属性拍平成字段**。

自己写 `ElementTree` 遍历每次都要重写三件事：命名空间怎么处理、属性要不要收、
文本里的空白要不要裁。这个插件把这三件事变成三个显式开关。

## 判据

1. **命名空间默认剥离**（`{uri}tag` → `tag`）。开关 `keep_namespace` 可保留。
   为什么默认剥：绝大多数使用场景里 URI 是常量，留着只会让字段名不可预测；
2. **属性以 `@` 前缀进字段**（`@id`），并且**与同名子节点不冲突**；
3. **重复子节点自动变数组** —— 这是 XML 与 JSON 的主要语义差，
   强行"只取第一个"会静默丢数据；
4. **文本裁空白，但保留内部结构**；`<a>  x  </a>` 得 `"x"`，
   `<a> x <b>y</b> z </a>` 得文本 `x z` 加子字段 `b`；
5. **解析失败明确报错**，不做"尽力而为"的部分解析（半份数据比没有更危险）。

## 契约

隔离子进程；**不能 import omnicrawler**；标准库 `xml.etree`；无网络。
"""

import xml.etree.ElementTree as ET

PLUGIN_METADATA = {
    "name": "xml-to-records",
    "version": "1.0.4",
    "description": "XML 摊平成记录（命名空间剥离、属性 @前缀、重复子节点自动成数组）",
    "plugin_types": ["processor", "parser"],
    "record_batch_v1": ["xml-rows"],
    "required_capabilities": {"processor.record_batch": 1, "processor.record_batch.xml": 1},
    "permissions": [],
    "license": "MIT",
    "execution_mode": "subprocess",
    "dependencies": [],
}


def _local(tag):
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _node_to_value(node, keep_namespace):
    key = node.tag if keep_namespace else _local(node.tag)
    children = list(node)
    text = (node.text or "").strip()

    if not children and not node.attrib:
        return key, text

    value = {}
    local_counts = {}
    for name in node.attrib:
        local = _local(name)
        local_counts[local] = local_counts.get(local, 0) + 1
    # Only ambiguous attributes need their full expanded name. Preserve all
    # values regardless of the XML attribute order or namespace prefix used.
    for name, attr in sorted(node.attrib.items()):
        local = _local(name)
        key_name = name if keep_namespace or local_counts[local] > 1 else local
        value[f"@{key_name}"] = attr

    if children:
        for child in children:
            child_key, child_value = _node_to_value(child, keep_namespace)
            if child_key in value:
                existing = value[child_key]
                if isinstance(existing, list):
                    existing.append(child_value)
                else:
                    value[child_key] = [existing, child_value]
            else:
                value[child_key] = child_value
        # A child's own text was already delivered in its own field. Only the
        # parent's text and immediate child tails belong to the parent's #text.
        direct = [node.text or ""]
        for child in children:
            tail = child.tail or ""
            if direct[-1][-1:].isspace():
                tail = tail.lstrip()
            if tail:
                direct.append(tail)
        parent_text = "".join(direct).strip()
        if parent_text:
            value["#text"] = parent_text
    else:
        value["#text"] = text
    return key, value


def parse_xml(text, record_path=None, keep_namespace=False):
    """解析并摊平。`record_path` 是条目节点的标签名（不含命名空间）。

    为空时：若根节点只有一个重复子节点类型，自动用它当条目；否则整份当一条。
    """
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        return {"records": [], "problems": [f"XML 解析失败: {exc}"]}

    problems = []
    children = list(root)

    if record_path:
        wanted = str(record_path)
        nodes = [n for n in root.iter()
                 if _local(n.tag) == wanted]
        if not nodes:
            return {"records": [], "problems": [
                f"没有找到标签为 {wanted!r} 的节点"]}
    else:
        tags = {}
        for child in children:
            tags[_local(child.tag)] = tags.get(_local(child.tag), 0) + 1
        repeated = [tag for tag, count in tags.items() if count > 1]
        if len(repeated) == 1:
            nodes = [c for c in children if _local(c.tag) == repeated[0]]
            problems.append(
                f"未指定 record_path，按唯一重复子节点 {repeated[0]!r} 作为条目")
        elif repeated:
            nodes = children
            problems.append(
                f"多个重复子节点 {sorted(repeated)}，按根的直接子节点作为记录"
                "（建议显式给 record_path）")
        else:
            nodes = [root]

    records = []
    for node in nodes:
        _, value = _node_to_value(node, keep_namespace)
        if isinstance(value, dict):
            records.append(value)
        else:
            records.append({"#text": value})

    return {"records": records, "problems": problems, "root": _local(root.tag)}


def _batch_key_source(node, field, keep_namespace):
    if field.startswith("@"):
        attr = field[1:]
        # An unqualified attribute remains distinguishable even alongside a:id.
        if attr in node.attrib:
            return "@" + attr
        matches = [name for name in node.attrib if _local(name) == attr]
        if len(matches) == 1 and not keep_namespace:
            return "@" + matches[0]
    else:
        matches = [c for c in node if (c.tag if keep_namespace else _local(c.tag)) == field]
        if len(matches) == 1:
            child = matches[0]
            # Legacy XML flattening trims element text. Reject a changed key rather
            # than silently equating e.g. " 001" with "001". Attributes stay exact.
            if not child.attrib and len(child) == 0 and child.text == (child.text or "").strip():
                return child.tag
    raise ValueError("XML 批次 record_key 必须来自单一、未裁剪的直接属性或文本子元素")


def _record_batch(body, options, offer):
    if (not isinstance(offer, dict) or set(offer) != {"version", "dataset"}
            or type(offer["version"]) is not int or offer["version"] != 1 or offer["dataset"] != "xml-rows"):
        raise ValueError("不支持的 XML 记录批次协议或数据集")
    path, field = options.get("record_path"), options.get("record_key")
    keep = options.get("keep_namespace", False)
    if (not isinstance(path, str) or not path.strip() or path != path.strip()
            or not isinstance(field, str) or not field.strip() or field == "#text" or type(keep) is not bool):
        raise ValueError("XML 批次需要显式 record_path、顶层字符串 record_key 和布尔 keep_namespace")
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise ValueError("XML 批次解析失败") from exc
    rows = []
    tag_name = key_source = None
    for node in root.iter():
        # Clark notation is exact. A bare element name may select only one
        # expanded name over the entire input; no XPath or implicit row guessing.
        if (node.tag if path.startswith("{") else _local(node.tag)) != path:
            continue
        if tag_name is not None and tag_name != node.tag:
            raise ValueError("record_path 命中不同命名空间，请使用 {URI}标签名")
        tag_name = node.tag
        _, data = _node_to_value(node, keep)
        key = data.get(field) if isinstance(data, dict) else None
        if (not isinstance(key, str) or not key.strip() or not key.isprintable()
                or len(key.encode("utf-8")) > 128):
            raise ValueError("XML 批次缺少有效的顶层字符串 record_key")
        source = _batch_key_source(node, field, keep)
        if key_source is not None and source != key_source:
            raise ValueError("record_key 在不同记录中来自不同命名空间")
        key_source = source
        rows.append({"key": key, "data": data})
    if not rows:
        raise ValueError("XML 批次未匹配 record_path，不能证明合法空结果")
    # The host owns duplicate/conflict handling, size limits and trusted provenance.
    return {"record_batch": {"version": 1, "dataset": "xml-rows", "rows": rows}}


def handle(operation, payload):
    if operation in ("processor.process", "parser.process"):
        from base64 import b64decode

        result = payload["result"]
        options = payload.get("options") or {}
        if "record_batch_offer" in payload:
            if operation != "processor.process":
                raise ValueError("XML 批次仅支持 processor.process")
            return _record_batch(b64decode(result["body_b64"], validate=True), options, payload["record_batch_offer"])
        parsed = parse_xml(b64decode(result["body_b64"], validate=True),
                           record_path=options.get("record_path"),
                           keep_namespace=bool(options.get("keep_namespace")))
        if not parsed["records"] and parsed["problems"]:
            raise ValueError("; ".join(parsed["problems"]))
        return {"records": [{"source_url": result["final_url"], "record_type": "xml_row", "data": item}
                            for item in parsed["records"]]}
    if operation in ("parse", "process"):
        text = payload.get("text") or payload.get("content") or ""
        result = parse_xml(
            text,
            record_path=payload.get("record_path"),
            keep_namespace=bool(payload.get("keep_namespace")),
        )
        result["count"] = len(result["records"])
        return result
    return {"operation": operation}
