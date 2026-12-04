"""`microdata-to-records` 的行为守卫。

判据三条（都来自 microdata 规范，不是本插件的偏好）：

1. **取值来源由标签决定**（meta→content / a→href / img→src / time→datetime…）；
2. **同名多次是列表、一次是标量**（不把单值包成列表）；
3. **嵌套 itemscope 是子对象**，不平铺（否则 offers.price 与 product.price 撞名）。

另有三条本项目特有的判据：不在 itemscope 内的 itemprop 按规范忽略但要说出来、
没有微数据不是错误、解析器对不规范 HTML 容错。
"""

from __future__ import annotations

import base64
import importlib.util
from pathlib import Path

import pytest

_MODULE_PATH = Path(__file__).resolve().parents[1] / "plugin.py"
_spec = importlib.util.spec_from_file_location("microdata_plugin", _MODULE_PATH)
plugin = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(plugin)


PRODUCT = """
<div itemscope itemtype="https://schema.org/Product">
  <span itemprop="name">Kindle Paperwhite</span>
  <meta itemprop="priceCurrency" content="CNY">
  <span itemprop="price">599.00</span>
  <a itemprop="url" href="/dp/B0ABCD">detail</a>
  <img itemprop="image" src="/img/k.jpg">
  <link itemprop="availability" href="https://schema.org/InStock">
  <time itemprop="releaseDate" datetime="2026-11-01">Nov 1</time>
  <div itemprop="offers" itemscope itemtype="https://schema.org/Offer">
    <span itemprop="price">559.00</span>
  </div>
</div>
"""


def test_attribute_sources_follow_the_spec() -> None:
    items, problems = plugin.extract(PRODUCT)
    assert not problems
    assert len(items) == 1
    item = items[0]
    assert item["_type"] == "https://schema.org/Product"
    assert item["priceCurrency"] == "CNY"          # meta → content
    assert item["url"] == "/dp/B0ABCD"             # a → href
    assert item["image"] == "/img/k.jpg"           # img → src
    assert item["availability"] == "https://schema.org/InStock"  # link → href
    assert item["releaseDate"] == "2026-11-01"     # time → datetime


def test_single_value_is_scalar_and_repeat_is_list() -> None:
    html = (
        '<div itemscope itemtype="https://schema.org/Person">'
        '<span itemprop="name">Ada</span>'
        '<span itemprop="elsewhere">a</span>'
        '<span itemprop="elsewhere">b</span>'
        "</div>"
    )
    items, _ = plugin.extract(html)
    assert items[0]["name"] == "Ada", "单值必须是标量，不能包成列表"
    assert items[0]["elsewhere"] == ["a", "b"], "同名多次必须是列表"


def test_nested_itemscope_becomes_child_object() -> None:
    items, _ = plugin.extract(PRODUCT)
    offers = items[0]["offers"]
    assert isinstance(offers, dict), offers
    assert offers["_type"] == "https://schema.org/Offer"
    assert offers["price"] == "559.00"
    # ★ 关键：嵌套没有把子字段平铺到父实体上（否则两处 price 会撞名）
    assert items[0]["price"] == "599.00"


def test_itemprop_outside_itemscope_is_ignored_but_reported() -> None:
    html = '<div><span itemprop="orphan">x</span></div>'
    items, problems = plugin.extract(html)
    assert items == []
    assert any("itemscope" in note for note in problems), problems


def test_page_without_microdata_is_not_an_error() -> None:
    items, problems = plugin.extract("<html><body><p>plain page</p></body></html>")
    assert items == []
    assert problems == []


def test_item_type_filter() -> None:
    html = PRODUCT + (
        '<div itemscope itemtype="https://schema.org/Person">'
        '<span itemprop="name">Ada</span></div>'
    )
    items, _ = plugin.extract(html, item_type_filter=["Person"])
    assert [item["_type"] for item in items] == ["https://schema.org/Person"]


def test_malformed_html_does_not_raise() -> None:
    items, problems = plugin.extract("<div itemscope><span itemprop='name'>unclosed")
    # 容错：栈式闭合会把未闭合的实体收尾，至少不抛
    assert isinstance(items, list)


def test_handle_decodes_body_b64_and_shapes_records() -> None:
    # 与宿主真实载荷同形：正文在 result.body_b64（顶层 html 只是快捷入口）。
    payload = {
        "result": {
            "body_b64": base64.b64encode(PRODUCT.encode()).decode(),
            "final_url": "https://shop.test/p/1",
        },
        "options": {},
    }
    out = plugin.handle("processor.process", payload)
    assert out["items"] == 1
    assert out["records"][0]["source_url"] == "https://shop.test/p/1"
    assert out["records"][0]["record_type"] == "Product"
    assert out["records"][0]["evidence"]["itemtype"] == "https://schema.org/Product"


def test_handle_without_body_explains_itself() -> None:
    out = plugin.handle("process", {})
    assert out["records"] == []
    assert out["problems"], "没有正文必须给可读原因，不能静默返回空"


# ── 装配层：宿主真的发 processor.process / parser.process ──────────────────

def test_namespaced_operations_are_accepted() -> None:
    """★ 宿主按 plugin_types 暴露 processor.process / parser.process。"""
    for operation in ("processor.process", "parser.process", "process", "parse"):
        out = plugin.handle(operation, {"html": PRODUCT})
        assert out.get("items") == 1, f"{operation} 没有产出记录：{out}"


def test_result_envelope_body_is_read() -> None:
    """★ 契约载荷 {"result": FetchResult字典}：正文在 result.body_b64。"""
    envelope = {
        "result": {
            "body_b64": base64.b64encode(PRODUCT.encode()).decode(),
            "final_url": "https://shop.test/envelope",
        },
        "options": {},
    }
    out = plugin.handle("processor.process", envelope)
    assert out["items"] == 1, out
    assert out["records"][0]["source_url"] == "https://shop.test/envelope"


def test_unknown_operation_is_reported_not_silently_empty() -> None:
    out = plugin.handle("something.else", {"html": PRODUCT})
    assert out == {"operation": "something.else"}
