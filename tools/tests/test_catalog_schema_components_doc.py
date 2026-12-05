"""B4-7：CATALOG_SCHEMA.md 必须有 components[] 章节，且覆盖 catalog 里实际出现的每个键。

## 为什么这条门禁必须存在

实测（2026-12-05）：CATALOG_SCHEMA.md 有插件章节、模板章节，**唯独没有组件章节**
—— 这是 36 个组件条目字段参差不齐、没人校验的根源。文档缺章节时，条目字段的
「必填 / 可选 / 派生」无处可查，新加字段也没有登记处。

## 判据

- 文档必须有 components[] 章节，且**实际存在的每个键都被登记**；
- summary / category 必须作为 **B4-8 派生字段**预留登记（当前 catalog 0/36 有）；
- 反向断言：从文档里删掉一个「实际存在」的字段行，判据必须转红；
- **空集合必须判红**：catalog 里没有组件时不得算通过（夹具失效要显式报出来）。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

_REGISTRY = Path(__file__).resolve().parents[2]
_SCHEMA_MD = _REGISTRY / "CATALOG_SCHEMA.md"
_CATALOG = _REGISTRY / "catalog.json"

_SECTION_HEADING = "## 组件条目字段（" + chr(96) + "components[]" + chr(96) + "）"
#: B4-8 将新增的派生字段；当前 catalog 里 0/36 存在，但契约必须先登记。
_RESERVED_DERIVED = ("summary", "category")

_ROW_RE = re.compile(r"^\|\s*" + chr(96) + r"([A-Za-z_][A-Za-z0-9_]*)" + chr(96) + r"\s*\|")


def _components_section(text: str) -> str:
    """截取 components[] 章节正文（到下一个二级标题为止）。"""
    start = text.find(_SECTION_HEADING)
    assert start >= 0, "CATALOG_SCHEMA.md 缺少章节标题: " + _SECTION_HEADING
    rest = text[start + len(_SECTION_HEADING):]
    end = rest.find("\n## ")
    return rest if end < 0 else rest[:end]


def documented_fields(text: str) -> set[str]:
    """components[] 章节表格里登记的字段名集合。"""
    found: set[str] = set()
    for line in _components_section(text).splitlines():
        match = _ROW_RE.match(line)
        if match:
            found.add(match.group(1))
    return found


def actual_fields(catalog: dict) -> set[str]:
    entries = catalog.get("components") or []
    assert entries, "catalog.json 里没有组件条目 —— 夹具失效，空集合必须判红"
    return {key for entry in entries for key in entry}


def test_components_section_exists() -> None:
    text = _SCHEMA_MD.read_text(encoding="utf-8")
    assert _SECTION_HEADING in text, "CATALOG_SCHEMA.md 缺 components[] 章节"
    assert documented_fields(text), "components[] 章节没有登记任何字段（空集合判红）"


def test_every_actual_component_key_is_documented() -> None:
    """catalog 里实际出现的每个键都必须在 components[] 章节登记。"""
    documented = documented_fields(_SCHEMA_MD.read_text(encoding="utf-8"))
    actual = actual_fields(json.loads(_CATALOG.read_text(encoding="utf-8")))
    missing = sorted(actual - documented)
    assert not missing, (
        "catalog.json 组件条目有未登记的字段 %r —— "
        "新增字段必须先在 CATALOG_SCHEMA.md 的 components[] 章节登记契约" % (missing,)
    )


def test_b4_8_derived_fields_are_reserved() -> None:
    """summary / category 必须已作为 B4-8 派生字段登记（哪怕 catalog 里还没有）。"""
    text = _SCHEMA_MD.read_text(encoding="utf-8")
    documented = documented_fields(text)
    section = _components_section(text)
    for field in _RESERVED_DERIVED:
        assert field in documented, (
            "components[] 章节缺 %s 的契约登记 —— B4-8 按本章节实现派生字段" % field
        )
        row = [line for line in section.splitlines()
               if _ROW_RE.match(line) and _ROW_RE.match(line).group(1) == field]
        assert row and all("B4-8" in line for line in row), (
            "%s 必须标注为 B4-8 派生（判据见该任务）" % field
        )


def test_removing_a_documented_actual_field_is_red() -> None:
    """反向断言：删掉一个「实际存在」的字段行，未覆盖判据必须转红。"""
    text = _SCHEMA_MD.read_text(encoding="utf-8")
    actual = actual_fields(json.loads(_CATALOG.read_text(encoding="utf-8")))
    documented = documented_fields(text)
    present = sorted(actual & documented)
    assert present, "夹具失效：文档与 catalog 没有任何共同字段，反向断言无从下手"

    victim = present[0]
    section = _components_section(text)
    kept = []
    for line in section.splitlines():
        match = _ROW_RE.match(line)
        if match and match.group(1) == victim:
            continue
        kept.append(line)
    mutated = text.replace(section, "\n".join(kept))
    assert victim not in documented_fields(mutated), "夹具失效：未能删掉该字段行"
    missing = sorted(actual - documented_fields(mutated))
    assert victim in missing, (
        "反向断言失效：删掉 %s 的登记行后判据仍然判绿" % victim
    )


def test_empty_components_list_is_red() -> None:
    """空集合必须判红：catalog 没有组件时不得算「文档已覆盖」。"""
    try:
        actual_fields({"components": []})
    except AssertionError:
        return
    raise AssertionError("空组件集合被算作通过 —— 空集合必须判红")
