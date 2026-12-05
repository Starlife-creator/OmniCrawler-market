"""B4-7：validate.yml 触发面必须覆盖 components/**（push 与 pull_request 两侧）。

## 为什么这条门禁必须存在

`components/**` 是 `validate-catalog` 的**校验输入**：组件条目由
`catalog_lib/build.py::_entry_from_component_recipe` 从
`components/<分类>/<id>/recipe.json` 派生（`recipe_digest` 等），改了配方字节
⇒ catalog 与配方不同步。

实测缺口（2026-12-05）：`validate.yml` 的 push / pull_request `paths` 都没有
`components/**`，而 `components-runnable.yml` 只跑「配方能跑」校验、
**不跑** `generate_catalog.py --check` ⇒ 配方与 catalog 不同步时 CI 一声不吭，
发现页继续展示旧数据。

## 判据

- `covers_components()` 要求**两侧** paths 都含 `components/**`；
- 反向断言：任一侧拿掉 `components/**`，`covers_components()` 必须返回 False；
- **空集合必须判红**：paths 缺失或为空列表时不得算作已覆盖。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

_REGISTRY = Path(__file__).resolve().parents[2]
_VALIDATE_YML = _REGISTRY / ".github" / "workflows" / "validate.yml"

_REQUIRED = "components/**"
_EVENTS = ("push", "pull_request")


def _triggers(text: str) -> dict[str, Any]:
    """解析 validate.yml 的 on: 块。

    PyYAML（YAML 1.1）把裸 `on` 解析成布尔 True —— 两种键都取，
    否则这个解析器对真实文件直接失效。
    """
    parsed = yaml.safe_load(text)
    triggers = parsed.get("on")
    if triggers is None:
        triggers = parsed.get(True)
    assert isinstance(triggers, dict), "validate.yml 的 on: 必须是映射"
    return triggers


def _paths(triggers: dict[str, Any], event: str) -> list[str]:
    block = triggers.get(event)
    if not isinstance(block, dict):
        return []
    paths = block.get("paths")
    return [str(item) for item in paths] if isinstance(paths, list) else []


def covers_components(text: str) -> bool:
    """validate.yml 是否在 push 与 pull_request **两侧**都触发 components/**。"""
    triggers = _triggers(text)
    return all(_REQUIRED in _paths(triggers, event) for event in _EVENTS)


def _dump(triggers: dict[str, Any]) -> str:
    return yaml.safe_dump({"on": triggers}, allow_unicode=True, sort_keys=False)


def test_real_validate_yml_covers_components_on_both_events() -> None:
    """真实仓库的 validate.yml 两侧 paths 都必须含 components/**。"""
    text = _VALIDATE_YML.read_text(encoding="utf-8")
    triggers = _triggers(text)
    for event in _EVENTS:
        paths = _paths(triggers, event)
        assert paths, f"{event}.paths 是空集合 —— 触发面整体缺失必须判红"
        assert _REQUIRED in paths, (
            f"{event}.paths 缺 {_REQUIRED}：配方改动拿不到 validate-catalog，"
            "catalog 与配方不同步时 CI 不报告"
        )
    assert covers_components(text)


@pytest.mark.parametrize("event", _EVENTS)
def test_removing_components_from_either_event_is_red(event: str) -> None:
    """反向断言：任一侧拿掉 components/**，判据必须转红（守卫不是恒真）。"""
    text = _VALIDATE_YML.read_text(encoding="utf-8")
    triggers = _triggers(text)
    assert _REQUIRED in _paths(triggers, event), "夹具失效：真实文件本就不含该路径"

    mutated = dict(triggers)
    mutated[event] = {
        **triggers[event],
        "paths": [item for item in _paths(triggers, event) if item != _REQUIRED],
    }
    assert not covers_components(_dump(mutated)), (
        f"反向断言失效：{event}.paths 去掉 {_REQUIRED} 后仍然判绿"
    )


@pytest.mark.parametrize("event", _EVENTS)
def test_empty_paths_is_red(event: str) -> None:
    """空集合必须判红：paths 为空列表时不得算作「已覆盖」。"""
    triggers = _triggers(_VALIDATE_YML.read_text(encoding="utf-8"))
    mutated = dict(triggers)
    mutated[event] = {**triggers[event], "paths": []}
    assert not covers_components(_dump(mutated)), (
        f"空 paths 不得被算作已覆盖（{event}）"
    )


@pytest.mark.parametrize("event", _EVENTS)
def test_missing_paths_key_is_red(event: str) -> None:
    """paths 键整体缺失同样判红（不得靠「没配就没有反例」蒙混过关）。"""
    triggers = _triggers(_VALIDATE_YML.read_text(encoding="utf-8"))
    mutated = dict(triggers)
    mutated[event] = {key: value for key, value in triggers[event].items() if key != "paths"}
    assert not covers_components(_dump(mutated)), (
        f"缺 paths 键不得被算作已覆盖（{event}）"
    )


def test_components_runnable_workflow_does_not_run_catalog_check() -> None:
    """记录两条工作流的分工：components-runnable 不跑 --check，故 validate.yml 必须自己触发。

    这条不是「断言现状恒真」，而是把「谁负责 --check」钉死：一旦有人把
    --check 挪进 components-runnable.yml，本条会提示触发面需要重新评估。
    """
    runnable = (
        _REGISTRY / ".github" / "workflows" / "components-runnable.yml"
    ).read_text(encoding="utf-8")
    assert "generate_catalog.py" not in runnable, (
        "components-runnable.yml 现在跑了 generate_catalog —— "
        "请复核 validate.yml 的 components/** 触发面是否仍需保留"
    )
    validate = _VALIDATE_YML.read_text(encoding="utf-8")
    assert "tools/generate_catalog.py --check" in validate, (
        "validate.yml 必须自己跑 generate_catalog --check（组件条目的唯一一致性门禁）"
    )
