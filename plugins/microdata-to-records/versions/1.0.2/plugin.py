"""schema.org microdata → 记录：把 itemprop/itemscope 标注的语义直接抽成字段。

## 为什么需要

真实站点（电商、招聘、食谱、活动）大量用 **microdata** 标注：

    <div itemscope itemtype="https://schema.org/Product">
      <span itemprop="name">Kindle</span>
      <span itemprop="price">599.00</span>
      <a itemprop="url" href="/dp/B0">详情</a>
    </div>

这些 itemprop **就是站点自己声明的字段语义**，比 class 名 / "第三个 td" 可靠得多。
本仓的字段推断已把 itemprop 当强信号，但**没有一条把整块 microdata 直接产出成
结构化记录**的通道 —— 于是用户仍要逐个手写选择器。

## 判据（不猜）

1. **只认显式标注**：itemscope 划实体边界，itemprop 划字段边界；不在任何
   itemscope 内的 itemprop 按规范忽略，并记一条可读问题；
2. **取值按 microdata 规范**（不是"一律取文本"）：meta→content、a/link→href、
   img/audio/video/source/track→src、object→data、data/meter→value、time→datetime，
   其余取文本 —— 这条顺序是规范写死的，**不是启发式**；
3. **同名 itemprop 多次 ⇒ 列表**，一次 ⇒ 标量。不把单值包装成列表，
   免得用户每个字段都要 [0]；
4. **嵌套 itemscope**（itemprop 同时带 itemscope）收成子对象，不平铺 ——
   平铺会让 offers.price 与 product.price 撞名；
5. **顶层实体按出现顺序输出**，不排序；_type 保留完整 itemtype；
6. 没有 microdata **不是异常**：返回空数组 + 可读 problems，由调用方判断是
   "这页没有结构化数据"还是配置写错。

## 契约

隔离子进程；**不能 import omnicrawler**；只用标准库 html.parser；无网络、无 IO。
"""

import base64
from html.parser import HTMLParser

PLUGIN_METADATA = {
    "name": "microdata-to-records",
    "version": "1.0.2",
    "description": "schema.org microdata（itemscope/itemprop）转结构化记录，按规范解析属性取值",
    "plugin_types": ["processor", "parser"],
    "permissions": [],
    "license": "MIT",
    "execution_mode": "subprocess",
    "dependencies": [],
}

#: 规范里"取值来自属性"的标签 → (属性名, 缺属性时是否回退文本)。
_ATTR_VALUE = {
    "meta": ("content", False),
    "audio": ("src", True),
    "embed": ("src", True),
    "iframe": ("src", True),
    "img": ("src", True),
    "source": ("src", True),
    "track": ("src", True),
    "video": ("src", True),
    "a": ("href", True),
    "area": ("href", True),
    "link": ("href", True),
    "object": ("data", True),
    "data": ("value", True),
    "meter": ("value", True),
    "time": ("datetime", True),
}

#: 忽略整个子树：其中的标注也不属于页面的有效实体。
_INERT = frozenset({"script", "style", "template", "noscript"})


class _Item:
    """一个 itemscope 实体。"""

    __slots__ = ("itemtype", "props", "order")

    def __init__(self, itemtype):
        self.itemtype = itemtype
        self.props = {}
        self.order = []

    def add(self, name, value):
        if name not in self.props:
            self.props[name] = []
            self.order.append(name)
        self.props[name].append(value)

    def replace_placeholder(self, name, value):
        values = self.props.get(name)
        if values:
            for position in range(len(values) - 1, -1, -1):
                if values[position] is None:
                    values[position] = value
                    return True
        return False

    def as_dict(self):
        data = {}
        if self.itemtype:
            data["_type"] = self.itemtype
        for name in self.order:
            values = [value for value in self.props[name] if value is not None]
            if not values:
                continue
            data[name] = values[0] if len(values) == 1 else values
        return data


class _MicrodataParser(HTMLParser):
    """单遍栈式解析：进入 itemscope 压栈，退出时挂到父实体或输出。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        #: 栈帧：(tag, item|None, itemprop|None, 文本收集器|None)
        self._stack = []
        self.items = []
        self.problems = []
        self._inert = []

    def _current_item(self):
        for frame in reversed(self._stack):
            if frame[1] is not None:
                return frame[1]
        return None

    def _pending_text_prop(self):
        for frame in reversed(self._stack):
            if frame[3] is not None:
                return frame[3]
        return None

    def handle_starttag(self, tag, attrs):
        if tag in _INERT:
            self._inert.append(tag)
            return
        if self._inert:
            return
        attributes = {name.lower(): (value or "") for name, value in attrs}
        if tag in {"br", "hr"}:
            state = self._pending_text_prop()
            if state is not None:
                state["parts"].append("\n")
            return

        itemscope = "itemscope" in attributes
        itemprop = attributes.get("itemprop", "").strip()
        itemtype = attributes.get("itemtype", "").strip()

        item = _Item(itemtype) if itemscope else None
        holds_text = None
        parent = self._current_item()

        if itemprop:
            if parent is None:
                self.problems.append(
                    "itemprop=" + repr(itemprop) + " 不在任何 itemscope 内，按规范忽略"
                )
            elif item is not None:
                parent.add(itemprop, None)  # 占位，退出时填真实对象
            else:
                spec = _ATTR_VALUE.get(tag)
                raw = ""
                if spec is not None:
                    attribute, fallback = spec
                    raw = attributes.get(attribute, "")
                    if not raw and not fallback:
                        raw = ""
                if raw:
                    parent.add(itemprop, _clean(raw))
                else:
                    holds_text = {"item": parent, "name": itemprop, "parts": []}

        self._stack.append((tag, item, itemprop or None, holds_text))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self._inert:
            if tag == self._inert[-1]:
                self._inert.pop()
            return
        index = None
        for position in range(len(self._stack) - 1, -1, -1):
            if self._stack[position][0] == tag:
                index = position
                break
        if index is None:
            return
        while len(self._stack) > index:
            self._pop_frame()

    def _pop_frame(self):
        _tag, item, itemprop, holds_text = self._stack.pop()
        if holds_text is not None:
            text = _clean("".join(holds_text["parts"]))
            if text:
                holds_text["item"].add(holds_text["name"], text)
        if item is None:
            return
        parent = self._current_item()
        if parent is not None and itemprop:
            if not parent.replace_placeholder(itemprop, item.as_dict()):
                parent.add(itemprop, item.as_dict())
        else:
            self.items.append(item.as_dict())

    def handle_data(self, data):
        if self._inert:
            return
        state = self._pending_text_prop()
        if state is not None:
            state["parts"].append(data)


def _clean(text):
    return " ".join(str(text).split())


def _decode(body_b64):
    try:
        return base64.b64decode(str(body_b64).encode("ascii")).decode("utf-8", "replace")
    except (ValueError, AttributeError, TypeError):
        return ""


def extract(html_text, *, item_type_filter=None):
    """HTML → (顶层 microdata 实体列表, 问题列表)。"""
    parser = _MicrodataParser()
    try:
        parser.feed(html_text or "")
        parser.close()
    except Exception as exc:  # noqa: BLE001 - 不可信 HTML：解析失败要给可读原因
        parser.problems.append("HTML 解析中断: " + type(exc).__name__ + ": " + str(exc))
    items = [item for item in parser.items]
    wanted = [str(token).strip().lower() for token in (item_type_filter or []) if str(token).strip()]
    if wanted:
        items = [
            item for item in items
            if any(token == ty or token == ty.rstrip("/").rsplit("/", 1)[-1]
                   for token in wanted for ty in str(item.get("_type", "")).lower().split())
        ]
    return items, parser.problems


def handle(operation, payload):
    # ★ 宿主实际发来的是**带命名空间**的操作名（processor.process / parser.process，
    #   见 plugin_loader 按 plugin_types 注册的适配器工厂）。只认裸 process 会落到最后
    #   那行 {"operation": operation} —— 适配器读 records 得空列表，于是"一条都没抽到"
    #   看起来像"这页没有微数据"。本插件第一版就是这样，用真实子进程适配器跑出
    #   records=0，而当时的单测自己造 payload 反而全绿。裸名保留给直接调用。
    if operation in ("processor.process", "parser.process", "process", "parse"):
        # ★ 契约载荷是 {"result": FetchResult字典, "options": {...}}，响应正文在
        #   result.body_b64，不在顶层。顶层 html 是给直接调用者（测试 / 手工）的快捷入口。
        envelope = payload.get("result")
        if not isinstance(envelope, dict):
            envelope = {}
        raw_html = payload.get("html")
        if raw_html is None:
            raw_html = _decode(envelope.get("body_b64") or "")
        if not raw_html:
            return {"records": [], "items": 0, "types": {}, "problems": ["没有可解析的 HTML 正文"]}
        options = payload.get("options") or {}
        wanted = options.get("item_type", options.get("types",
                             payload.get("item_type", payload.get("types"))))
        if isinstance(wanted, str):
            wanted = [wanted]
        items, problems = extract(raw_html, item_type_filter=wanted)
        if not items and not problems:
            problems = (["没有匹配筛选条件的顶层实体"] if wanted else
                        ["这一页没有任何 itemscope 标注（不是解析失败）"])
        types = {}
        for item in items:
            key = str(item.get("_type") or "(未声明 itemtype)")
            types[key] = types.get(key, 0) + 1
        source_url = str(envelope.get("final_url") or "")
        records = []
        for item in items:
            record_type = str(item.get("_type") or "microdata_item").rstrip("/").rsplit("/", 1)[-1]
            records.append(
                {
                    "source_url": source_url,
                    "record_type": record_type or "microdata_item",
                    "data": item,
                    "evidence": {
                        "extractor": "microdata-to-records",
                        "itemtype": item.get("_type", ""),
                    },
                }
            )
        return {
            "records": records,
            "items": len(items),
            "types": types,
            "problems": problems,
        }
    return {"operation": operation}
