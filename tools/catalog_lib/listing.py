#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""listing.md 派生层：摘要与分类的唯一真源（纯函数，零时间源）。

为什么单独成模块：`build.py` 只负责聚合，派生判据（怎么从文案取摘要、
怎么从路径取分类）需要能**被反向断言**——把派生那行改回「不派生」，
发现页「36 张卡片摘要两两不同」的用例必须当场变红。判据散落在聚合函数里
就测不到这一层。

★ 全部函数**只用文件内容/路径**作输入：不读 git 时间、不读 mtime、不读
环境变量。catalog 生成必须可复现（`--check` 要求两次生成逐字节一致），
任何时间源都会让 `--check` 每次漂移。
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

#: listing.md 里「不是正文段落」的块起始行（标题 / 列表 / 代码围栏 / 表格 /
#: 引用 / 分隔线）。与发现页 `markdown_to_html` 的块判据同域，保证摘要取的是
#: 正文首段，而不是把表格分隔行或列表项当成摘要。
_LISTING_BLOCK_RE = re.compile(
    r"^(?:#{1,6}\s|[-*+]\s|\d+\.\s|```|\||>|---|\*\*\*|___)"
)


def listing_summary(text: str) -> str:
    """从 `listing.md` 派生一句话摘要：H1 之后的**第一个非空段落**。

    判据：
    - 先找第一个 H1（`# 标题`）；找不到 H1 则返回空串（由调用方 fail-closed）。
    - H1 之后跳过空行与块起始行，取第一段连续非空正文行，按空格拼成一行。
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    index = 0
    while index < len(lines) and not re.match(r"^#\s+\S", lines[index].strip()):
        index += 1
    if index >= len(lines):
        return ""
    index += 1
    while index < len(lines):
        stripped = lines[index].strip()
        if not stripped or _LISTING_BLOCK_RE.match(stripped):
            index += 1
            continue
        paragraph: list[str] = []
        while index < len(lines):
            current = lines[index].strip()
            if not current or _LISTING_BLOCK_RE.match(current):
                break
            paragraph.append(current)
            index += 1
        return " ".join(paragraph).strip()
    return ""


def listing_title(text: str) -> str:
    """从 `listing.md` 派生标题（H1 文本）；无 H1 返回空串。

    卡片摘要兜底用：宁可退到标题，也不再拿「协议/引擎」拼占位句——
    协议与引擎是配方声明，只属于详情页的「配方声明」面板。
    """
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = line.strip()
        if re.match(r"^#\s+\S", stripped):
            return stripped.lstrip("#").strip()
    return ""


def component_category(recipe_file: str) -> str:
    """从 recipe 路径的**父目录**派生分类：`components/convert/roman` → `convert`。

    扁平布局（`components/<id>/recipe.json`）没有分类层，返回空串——
    由调用方拒绝生成（fail-closed），而不是静默落成一个伪分类。
    """
    parts = [part for part in str(recipe_file).replace("\\", "/").split("/") if part]
    if len(parts) >= 4 and parts[0] == "components":
        return parts[1]
    return ""


def verify_listing_digest(directory: Path) -> str:
    """核对 `listing.md` 的 sha256 是否等于组件 `package.manifest.json` 里声明的值。

    ★ 这条把**两条签名轨接起来**：摘要派生自 `listing.md`，所以「改了文案却
    没重签」必须**当场失败**，而不是悄悄发布出去。

    返回 listing.md 的实际 sha256（不含前缀）。任何不一致都抛 ValueError：
    - 组件缺 `listing.md`（摘要无从派生）；
    - 缺 `package.manifest.json` 或清单未声明 `listing.md`（无签名锚点）；
    - 声明值与实际字节不一致（改了文案没重签）。
    """
    listing = directory / "listing.md"
    if not listing.is_file():
        raise ValueError(
            f"组件 {directory.name} 缺少 listing.md：摘要无从派生（fail-closed）"
        )
    manifest_path = directory / "package.manifest.json"
    if not manifest_path.is_file():
        raise ValueError(
            f"组件 {directory.name} 缺少 package.manifest.json：listing.md 无签名锚点"
        )
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"组件 {directory.name} 的 package.manifest.json 无法解析: {exc}"
        ) from exc
    files = manifest.get("files") if isinstance(manifest, dict) else None
    declared = files.get("listing.md") if isinstance(files, dict) else None
    if not isinstance(declared, str) or not declared.startswith("sha256:"):
        raise ValueError(
            f"组件 {directory.name} 的 package.manifest.json 未声明 listing.md 的 sha256"
        )
    actual = hashlib.sha256(listing.read_bytes()).hexdigest()
    if declared != f"sha256:{actual}":
        raise ValueError(
            f"组件 {directory.name} 的 listing.md 与创作者签名清单不一致："
            f"清单声明 {declared[:19]}…，实际 sha256:{actual[:16]}…"
            "（改了文案就必须重跑签名脚本）"
        )
    return actual


__all__ = [
    "component_category",
    "listing_summary",
    "listing_title",
    "verify_listing_digest",
]
