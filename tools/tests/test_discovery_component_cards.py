# SPDX-License-Identifier: MIT
"""B4-8：组件卡片的摘要/分类派生、标签去污染与签名轨核对。

每条守卫都带**反向断言**：把判据改回旧行为（不派生摘要、平台/引擎进标签、
改了 listing.md 不重签）时对应用例必须变红。

★ 摘要/分类在**产生数据的地方**修（`catalog_lib.build` 生成 catalog 时派生），
  渲染层只兜底 —— 所以这里用 `build_catalog()` 现算目录来渲染，
  而不是读仓库里已提交的 `catalog.json`：派生被摘掉时，本文件立刻判红，
  不依赖「提交者是否顺手重新生成过 catalog」。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from catalog_lib.build import build_catalog
from catalog_lib.listing import (
    component_category,
    listing_summary,
    listing_title,
    verify_listing_digest,
)
from discovery import _pages

_REGISTRY = Path(__file__).resolve().parents[2]
_PLACEHOLDER = "组件配方声明（引擎"
_POLLUTED_TAGS = {"linux", "windows", "macos", "generic"}


def _built_catalog() -> dict:
    """现算一份目录（sequence 固定，避免把磁盘序号带进判据）。"""
    return build_catalog(_REGISTRY, sequence=1)


def _component_cards(list_html: str) -> list[str]:
    return re.findall(
        r'<article class="card" data-kind="component".*?</article>',
        list_html,
        flags=re.DOTALL,
    )


def _card_summaries(list_html: str) -> list[str]:
    out = []
    for card in _component_cards(list_html):
        match = re.search(r'<p class="summary">(.*?)</p>', card, flags=re.DOTALL)
        out.append(match.group(1).strip() if match else "")
    return out


# --------------------------------------------------------------------------- 摘要

def test_component_card_summaries_are_pairwise_distinct_and_derived() -> None:
    """36 张组件卡片的 summary 必须**两两不同**，且等于 listing.md 派生值。

    反向断言：把 `build.py` 里的 summary 派生那行改回「不派生」，卡片会兜底到
    listing.md 的 H1 —— 本用例的「等于派生值」判据随即变红。
    """
    catalog = _built_catalog()
    components = catalog.get("components") or []
    assert components, "目录里必须有组件条目（空集合会让本用例恒真）"

    list_html = _pages._list_page(
        catalog,
        repo=_pages._FALLBACK_REPO,
        official=set(),
        logo="",
        web_assets=None,
        site_root_url="https://example.invalid/",
    )
    cards = _component_cards(list_html)
    assert len(cards) == len(components), (
        f"组件卡片数 {len(cards)} != 目录组件数 {len(components)}"
    )

    summaries = _card_summaries(list_html)
    assert all(summaries), "组件卡片不得出现空摘要"
    assert len(set(summaries)) == len(summaries), (
        "组件卡片摘要必须两两不同；重复项："
        + repr(sorted({s for s in summaries if summaries.count(s) > 1})),
    )

    # 摘要必须来自 listing.md 的 H1 后首段（而不是 H1 兜底或占位句）
    expected = {
        str(entry["id"]): listing_summary(
            (_REGISTRY / str(entry["description_file"])).read_text(encoding="utf-8")
        )
        for entry in components
    }
    for entry in components:
        entry_id = str(entry["id"])
        assert str(entry.get("summary") or "") == expected[entry_id], (
            f"组件 {entry_id} 的 catalog summary 不是 listing.md 派生值"
        )


def test_component_card_never_uses_protocol_or_engine_as_summary() -> None:
    catalog = _built_catalog()
    list_html = _pages._list_page(
        catalog,
        repo=_pages._FALLBACK_REPO,
        official=set(),
        logo="",
        web_assets=None,
        site_root_url="https://example.invalid/",
    )
    assert _PLACEHOLDER not in list_html, "卡片不得再拿「协议 · 引擎」拼占位摘要"
    protocols = {
        str((entry.get("entry") or {}).get("protocol") or "")
        for entry in (catalog.get("components") or [])
    } - {""}
    assert protocols, "夹具失效：组件应当声明 entry.protocol"
    for protocol in protocols:
        assert protocol not in list_html, f"协议 {protocol} 不该出现在列表页卡片正文"

    # 协议只保留在详情页「配方声明」面板
    detail = _pages._detail_page(
        (catalog.get("components") or [])[0],
        kind="component",
        repo=_pages._FALLBACK_REPO,
        official=set(),
        logo="",
        web_assets=None,
        site_root_url="https://example.invalid/",
        siblings=[],
        listing_markdown=None,
    )
    assert "配方声明与上游构件" in detail


def test_listing_summary_is_pure_function_of_content() -> None:
    """摘要派生不得读时间源：同一内容两次派生必须逐字相同。"""
    text = "# 标题\n\n第一段第一行\n第一段第二行\n\n## 小节\n\n- 列表项\n"
    assert listing_summary(text) == listing_summary(text) == "第一段第一行 第一段第二行"
    assert listing_title(text) == "标题"
    # H1 之后只有块构造（表格/列表）时派生不出段落 → 空串，由调用方 fail-closed
    assert listing_summary("# 标题\n\n| a | b |\n|---|---|\n| 1 | 2 |\n") == ""
    # 无 H1 也派生不出
    assert listing_summary("只有正文没有标题\n") == ""


# --------------------------------------------------------------------------- 分类

def test_component_category_derived_from_recipe_parent_directory() -> None:
    catalog = _built_catalog()
    components = catalog.get("components") or []
    assert components, "目录里必须有组件条目（空集合会让本用例恒真）"
    for entry in components:
        recipe_file = str(entry["recipe_file"])
        assert str(entry.get("category") or "") == component_category(recipe_file), (
            f"组件 {entry['id']} 的 category 不是 recipe 路径父目录派生值"
        )
        assert not str(entry.get("category") or "").startswith("component/"), (
            f"组件 {entry['id']} 仍是伪分类（engine 当分类）"
        )


def test_flat_component_layout_is_rejected_not_silently_pseudo_categorized() -> None:
    assert component_category("components/convert/roman/recipe.json") == "convert"
    assert component_category("components/roman/recipe.json") == ""


# --------------------------------------------------------------------------- 标签

def test_component_tags_exclude_platforms_and_engine() -> None:
    entry = {
        "id": "demo",
        "tags": ["OCR", "ocr"],
        "platforms": ["linux", "windows"],
        "entry": {"engine": "generic", "protocol": "ocr-file-v1"},
    }
    assert _pages._entry_tags(entry, "component") == ["OCR"]


def test_catalog_tag_bar_top20_has_no_platform_or_engine_names() -> None:
    catalog = _built_catalog()
    tagged = [
        ("plugin", e) for e in (catalog.get("plugins") or [])
    ] + [
        ("template", e) for e in (catalog.get("templates") or [])
    ] + [
        ("component", e) for e in (catalog.get("components") or [])
    ]
    stats = _pages._collect_catalog_tags(tagged, limit=_pages._TAG_CHIP_LIMIT)
    assert stats, "标签聚合结果为空（空集合判红：标签栏整段丢失也不该通过）"
    keys = [key for key, _label, _count in stats]
    polluted = sorted(set(keys) & _POLLUTED_TAGS)
    assert not polluted, f"标签胶囊前 {len(keys)} 位仍被平台/引擎名污染：{polluted}"


# --------------------------------------------------------------------------- 引擎

def test_engine_shown_only_for_ocr_domain_components() -> None:
    catalog = _built_catalog()
    components = catalog.get("components") or []
    assert components, "目录里必须有组件条目（空集合会让本用例恒真）"
    list_html = _pages._list_page(
        catalog,
        repo=_pages._FALLBACK_REPO,
        official=set(),
        logo="",
        web_assets=None,
        site_root_url="https://example.invalid/",
    )
    cards = _component_cards(list_html)
    assert len(cards) == len(components)

    ocr_ids = {
        str(entry["id"])
        for entry in components
        if entry.get("kind") != "data" and any(str(p).startswith("ocr.") for p in (entry.get("provides") or []))
    }
    assert ocr_ids, "夹具失效：目录里应当有 provides 以 ocr. 开头的组件"
    non_ocr = [str(e["id"]) for e in components if str(e["id"]) not in ocr_ids]
    assert non_ocr, "夹具失效：应当存在非 OCR 组件（否则「只在 OCR 域显示」恒真）"

    shown = 0
    for card in cards:
        entry_id = re.search(r"<code>([^<]+)</code>", card).group(1)
        has_engine = '<span class="k">引擎 ' in card
        if entry_id in ocr_ids:
            assert has_engine, f"OCR 组件 {entry_id} 应展示引擎"
            shown += 1
        else:
            assert not has_engine, f"非 OCR 组件 {entry_id} 不应展示恒为 generic 的引擎"
    assert shown == len(ocr_ids)


def test_legacy_ocr_language_data_card_is_not_an_engine() -> None:
    card = _pages._card(
        {"id": "fixture-language", "kind": "data", "entry": {"engine": "tesseract"},
         "provides": ["ocr.tesseract"], "summary": "需要另装 OCR 引擎 才能使用"},
        kind="component", official=set(), order=0,
    )
    assert '<span class="k">引擎 ' not in card
    assert "需要另装 OCR 引擎" in card


# --------------------------------------------------------------------------- 签名轨

def _component_dir(tmp_path: Path, *, category: str = "convert") -> Path:
    directory = tmp_path / "components" / category / "demo"
    directory.mkdir(parents=True)
    listing = directory / "listing.md"
    listing.write_text("# 演示组件\n\n把输入转成输出。\n", encoding="utf-8")
    import hashlib

    (directory / "package.manifest.json").write_text(
        json.dumps(
            {
                "files": {
                    "listing.md": "sha256:" + hashlib.sha256(listing.read_bytes()).hexdigest(),
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return directory


def test_listing_digest_matches_manifest_passes(tmp_path: Path) -> None:
    directory = _component_dir(tmp_path)
    assert len(verify_listing_digest(directory)) == 64


def test_listing_edited_without_resigning_is_rejected(tmp_path: Path) -> None:
    """★ 两条签名轨接起来：改了文案却没重签 ⇒ 当场失败，而不是悄悄发布。"""
    directory = _component_dir(tmp_path)
    (directory / "listing.md").write_text("# 演示组件\n\n改过文案。\n", encoding="utf-8")
    with pytest.raises(ValueError, match="listing.md 与创作者签名清单不一致"):
        verify_listing_digest(directory)


def test_missing_listing_or_manifest_is_rejected(tmp_path: Path) -> None:
    directory = _component_dir(tmp_path)
    (directory / "listing.md").unlink()
    with pytest.raises(ValueError, match="缺少 listing.md"):
        verify_listing_digest(directory)

    other = _component_dir(tmp_path / "second")
    (other / "package.manifest.json").unlink()
    with pytest.raises(ValueError, match="缺少 package.manifest.json"):
        verify_listing_digest(other)


def test_manifest_without_listing_entry_is_rejected(tmp_path: Path) -> None:
    directory = _component_dir(tmp_path)
    (directory / "package.manifest.json").write_text(
        json.dumps({"files": {"recipe.json": "sha256:" + "0" * 64}}, ensure_ascii=False),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="未声明 listing.md"):
        verify_listing_digest(directory)


def test_every_real_component_listing_matches_its_manifest() -> None:
    """真实仓里 36 个组件的 listing.md 必须与其创作者签名清单一致。"""
    recipes = sorted((_REGISTRY / "components").rglob("recipe.json"))
    assert recipes, "components/ 下没有任何 recipe.json（空集合判红）"
    for recipe in recipes:
        verify_listing_digest(recipe.parent)


def test_build_catalog_rejects_component_with_unsigned_listing(tmp_path: Path) -> None:
    """端到端：改了 listing.md 不重签 ⇒ build_catalog 直接拒绝生成目录。"""
    (tmp_path / "plugins").mkdir()
    directory = _component_dir(tmp_path)
    (directory / "recipe.json").write_text(
        json.dumps(
            {
                "name": "demo",
                "version": "1.0.0",
                "platforms": ["linux"],
                "architectures": ["x86_64"],
                "artifacts": [{"url": "https://example.invalid/a.whl", "sha256": "0" * 64}],
                "entry": {"path": "entry.json", "protocol": "ocr-file-v1", "engine": "generic"},
                "provides": ["convert.demo"],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    catalog = build_catalog(tmp_path, sequence=1)
    entry = catalog["components"][0]
    assert entry["summary"] == "把输入转成输出。"
    assert entry["category"] == "convert"

    # 改文案不重签 ⇒ 拒绝生成
    (directory / "listing.md").write_text("# 演示组件\n\n偷偷改了文案。\n", encoding="utf-8")
    with pytest.raises(ValueError, match="listing.md 与创作者签名清单不一致"):
        build_catalog(tmp_path, sequence=1)


def test_build_catalog_rejects_flat_component_layout(tmp_path: Path) -> None:
    """扁平布局没有分类层 ⇒ 拒绝生成，而不是落成伪分类。"""
    (tmp_path / "plugins").mkdir()
    directory = tmp_path / "components" / "demo"
    directory.mkdir(parents=True)
    listing = directory / "listing.md"
    listing.write_text("# 演示组件\n\n把输入转成输出。\n", encoding="utf-8")
    import hashlib

    (directory / "package.manifest.json").write_text(
        json.dumps(
            {"files": {"listing.md": "sha256:" + hashlib.sha256(listing.read_bytes()).hexdigest()}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (directory / "recipe.json").write_text(
        json.dumps(
            {
                "name": "demo",
                "version": "1.0.0",
                "platforms": ["linux"],
                "architectures": ["x86_64"],
                "artifacts": [{"url": "https://example.invalid/a.whl", "sha256": "0" * 64}],
                "entry": {"path": "entry.json", "protocol": "ocr-file-v1", "engine": "generic"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="没有分类层"):
        build_catalog(tmp_path, sequence=1)


def test_derivation_is_reproducible_across_two_builds() -> None:
    """派生不得引入时间源：两次构建的组件条目必须逐字段相同。"""
    first = _built_catalog()["components"]
    second = _built_catalog()["components"]
    assert first == second
    assert not any(entry.get("updated_at") for entry in first), (
        "不得为「最近更新」排序编造日期（--check 要求可复现）"
    )
