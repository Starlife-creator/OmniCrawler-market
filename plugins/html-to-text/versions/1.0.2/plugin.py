"""HTML 转纯文本插件：给下游（全文检索 / 摘要 / 人工复核）一个可读的文本列。

## 为什么需要

抽出来的正文常带一整段 HTML。下游要用它做检索或过 LLM 时，
标签、脚本、样式表全是噪声；而直接用正则去标签会把 `a<b` 这类文字也吃掉。

## 做法（只用标准库）

用 `html.parser` 做**词法级**遍历，而不是正则：

- 丢弃 `script` / `style` / `noscript` 的内容（不只是标签）；
- 块级标签（p/div/li/br/tr/h1-h6）转换行，行内标签直接丢；
- `html.unescape` 解码实体（`&amp;` → `&`）；
- 压缩连续空白，但**保留段落分隔**。

## 判据

1. 不猜语义：不做「智能摘要」，只做确定性文本化；
2. 不丢文字：任何非 script/style 的文本节点都保留；
3. 幂等：对纯文本再跑一次结果不变。

## 契约约束

运行于隔离沙箱子进程，**不能 import omnicrawler**；只用标准库；无 IO。
"""

import html as _html
from html.parser import HTMLParser

PLUGIN_METADATA = {
    "name": "html-to-text",
    "version": "1.0.2",
    "description": "HTML 转可读纯文本（去脚本样式、保留段落、解码实体）",
    "plugin_types": ["processor", "transformer"],
    "permissions": [],
    "license": "MIT",
    "execution_mode": "subprocess",
    "dependencies": [],
}

#: 内容整体丢弃的标签（不是丢标签，是丢**里面**的东西）。
_DROP_CONTENT = frozenset({"script", "style", "noscript", "template", "svg"})

#: 转换行的块级标签。
_BLOCK = frozenset({
    "p", "div", "section", "article", "br", "li", "tr",
    "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "table",
})


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._drop_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in _DROP_CONTENT:
            self._drop_depth += 1
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in _DROP_CONTENT:
            self._drop_depth = max(0, self._drop_depth - 1)
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._drop_depth == 0 and data:
            self.parts.append(data)


def to_text(markup, *, max_chars=0):
    """HTML → 纯文本。`max_chars>0` 时按字符数截断（在词边界附近）。"""
    text = "" if markup is None else str(markup)
    # 先判纯文本：没有标签就只做实体解码 + 空白压缩（保证幂等）
    if "<" not in text:
        cleaned = _html.unescape(text)
    else:
        parser = _TextExtractor()
        try:
            parser.feed(text)
            parser.close()
        except Exception:
            # 解析器对畸形 HTML 很宽容，真抛了就当纯文本处理，不丢内容
            cleaned = _html.unescape(text)
        else:
            cleaned = _html.unescape("".join(parser.parts))

    lines = [" ".join(line.split()) for line in cleaned.splitlines()]
    # 连续空行折叠成一个段落分隔
    out_lines = []
    for line in lines:
        if line or (out_lines and out_lines[-1]):
            out_lines.append(line)
    result = "\n".join(out_lines).strip()

    if max_chars and len(result) > max_chars:
        cut = result[:max_chars]
        space = cut.rfind(" ")
        result = (cut[:space] if space > max_chars * 0.8 else cut).rstrip() + "…"
    return result


def handle(operation, payload):
    if operation == "processor.process":
        from base64 import b64decode

        result = payload["result"]
        options = payload.get("options") or {}
        body = b64decode(result["body_b64"], validate=True)
        from email.message import Message

        headers = result.get("headers") or {}
        header = next((v for k, v in headers.items() if k.lower() == "content-type"), "")
        message = Message()
        message["Content-Type"] = str(header or result.get("content_type") or "")
        encoding = options.get("encoding") or message.get_content_charset() or "utf-8"
        try:
            html = body.decode(encoding)
        except (LookupError, UnicodeError) as exc:
            raise ValueError(f"不能按声明的字符集 {encoding!r} 解码 HTML；请核对 encoding") from exc
        text = to_text(html, max_chars=int(options.get("max_chars") or 0))
        field = str(options.get("target_field") or "text")
        return {"records": [{
            "source_url": result["final_url"],
            "record_type": "html_text",
            "data": {field: text},
        }]}

    if operation == "transformer.transform":
        options = payload.get("options") or {}
        item = payload["record"]["data"]
        report = handle("process", {**options, "records": [item]})
        return {"data": report["records"][0]}

    if operation in {"process", "to_text"}:
        items = payload.get("records") or payload.get("items") or []
        field = str(payload.get("field") or "html")
        target = str(payload.get("target_field") or "text")
        max_chars = int(payload.get("max_chars") or 0)

        if operation == "to_text":
            return {"text": to_text(payload.get("html"), max_chars=max_chars)}

        out = []
        for item in items:
            if not isinstance(item, dict):
                out.append(item)
                continue
            enriched = dict(item)
            enriched[target] = to_text(item.get(field), max_chars=max_chars)
            out.append(enriched)
        return {"records": out, "count": len(out)}

    return {"operation": operation}
