"""插件 handle() 面对畸形输入**不许抛栈** —— 它是子进程，崩溃只留一句"执行失败"。

## 为什么需要这条（2026-11-30 实测）

用四个畸形 payload 探了全部 36 个插件的 handle("process", ...)：

| payload | 结果 |
|---|---|
| {} | 正常 |
| {"records": None} | 正常 |
| {"records": "not-a-list"} | **feed-builder 崩** AttributeError: 'str' has no 'get' |
| {"records": [None, 1, "x", {}]} | **feed-builder 崩** NoneType has no 'get' |

根因：直接 record.get(...) / channel.get(...)，没有先确认是对象。

**为什么这算缺陷而不是"用户自己传错"**：插件跑在隔离子进程里，异常栈经宿主
转述只剩"插件执行失败"。作者（或用户）拿不到 AttributeError: 'str' 这种线索，
排查成本极高。**输入不合规应当返回带说明的问题列表，而不是抛异常。**

## 判据

1. 非对象 channel / 非数组 records / 混入 None 的记录 ⇒ 不崩，返回
   problems 里写明原因；
2. 合法输入仍能正常构建（守卫不能把正路堵了）；
3. 跳过的记录数要能被看见，不静默丢弃。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_PLUGIN = (
    Path(__file__).resolve().parents[2] / "plugins" / "feed-builder" / "plugin.py"
)


def _load():
    spec = importlib.util.spec_from_file_location("feed_builder_probe", _PLUGIN)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def plugin():
    assert _PLUGIN.is_file(), _PLUGIN
    return _load()


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"records": None},
        {"records": "not-a-list"},
        {"records": [None, 1, "x", {}]},
        {"channel": "not-an-object", "records": []},
        {"format": "rss", "channel": [], "records": []},
    ],
)
def test_malformed_payload_does_not_raise(plugin, payload) -> None:
    """核心：畸形输入只许返回 problems，不许抛异常。"""
    result = plugin.handle("process", payload)
    assert isinstance(result, dict)


def test_non_object_records_are_reported_not_silently_dropped(plugin) -> None:
    result = plugin.handle(
        "process",
        {"format": "rss", "channel": {"title": "T", "link": "https://e.com", "description": "d"},
         "records": [None, 1, "x", {"title": "ok", "link": "https://e.com/1"}]},
    )
    joined = " ".join(result["problems"])
    assert "跳过 3 条非对象记录" in joined
    assert result["count"] == 1


def test_non_object_channel_is_reported(plugin) -> None:
    result = plugin.handle("process", {"format": "rss", "channel": "x", "records": []})
    assert any("channel 必须是对象" in p for p in result["problems"])


def test_non_list_records_is_reported(plugin) -> None:
    result = plugin.handle("process", {"format": "rss", "channel": {}, "records": "abc"})
    assert any("records 必须是数组" in p for p in result["problems"])


def test_valid_input_still_builds(plugin) -> None:
    """正方向：守卫不能把正常路径也堵了。"""
    result = plugin.handle(
        "build",
        {
            "format": "atom",
            "channel": {"title": "T", "id": "urn:t"},
            "records": [
                {"id": "1", "title": "a", "link": "https://e.com/1",
                 "published": "2026-11-30T10:00:00Z"}
            ],
        },
    )
    assert "<feed" in result["content"]
    assert result["count"] == 1
    assert result["problems"] == []


def test_unknown_format_is_reported_without_crash(plugin) -> None:
    result = plugin.handle("process", {"format": "nope", "channel": {}, "records": []})
    assert any("不支持的 feed 格式" in p for p in result["problems"])
