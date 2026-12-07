#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read-only checks for ONE unsigned source draft produced by new_submission.py."""

from __future__ import annotations

import argparse
import ast
import re
from pathlib import Path
from typing import Any, TextIO

import yaml

if __package__:
    from . import validate_submission as validator
    from .catalog_lib import common
else:  # python tools/check_draft.py
    import validate_submission as validator
    from catalog_lib import common

# Reuse the signed validator's AST/YAML payload checks, never its trust decision.
_SCAFFOLD_YAML_KEYS = set(common._ENTRY_KEYS) | common._TOP_LEVEL_EXTRA
DRAFT_VERSION_RE = re.compile(validator._SEMVER_VERSION)
_NON_DRAFT_MARKERS = validator.GENERATED | {"creator.identity", "plugin.py.sig", "template.yaml.sig"}


class _DraftLoader(yaml.SafeLoader):
    """Check explicit mapping keys before SafeLoader flattens legitimate YAML merges."""

    def __init__(self, stream: TextIO) -> None:
        super().__init__(stream)
        self._key_marks: dict[yaml.MappingNode, dict[Any, yaml.error.Mark]] = {}

    def compose_node(self, parent: yaml.Node | None, index: yaml.Node | int | None) -> yaml.Node:
        if not isinstance(parent, yaml.MappingNode) or index is not None:
            return super().compose_node(parent, index)
        # Capture the occurrence, not the anchor definition if the key is an alias.
        mark = self.peek_event().start_mark
        node = super().compose_node(parent, index)
        if isinstance(node, yaml.ScalarNode) and node.tag != "tag:yaml.org,2002:merge":
            # Compare the keys SafeLoader will actually put in the dict. Its special
            # '=' key is normalized to a string when flatten_mapping runs later.
            key = node.value if node.tag == "tag:yaml.org,2002:value" else self.construct_object(node)
            marks = self._key_marks.setdefault(parent, {})
            if key in marks:
                first = marks[key]
                raise ValueError(
                    f"{Path(mark.name).name}: 同一映射中重复的 YAML 键：首次在第 {first.line + 1} 行"
                    f"第 {first.column + 1} 列，再次在第 {mark.line + 1} 行第 {mark.column + 1} 列；"
                    "请合并两处设置或改正键名。"
                )
            marks[key] = mark
        return node


def _self_check_plugin(root: Path, package_id: str, yaml_meta: dict[str, Any]) -> None:
    tree = ast.parse((root / "plugin.py").read_text(encoding="utf-8"), filename="plugin.py")
    metadata = validator._plugin_metadata(tree)
    unknown = set(yaml_meta) - _SCAFFOLD_YAML_KEYS
    if unknown:
        raise ValueError(f"plugin.yaml 含 schema 未知字段: {sorted(map(str, unknown))}")
    for field in ("name", "version", "license", "compatible_core"):
        if not isinstance(yaml_meta.get(field), str) or not yaml_meta[field].strip():
            raise ValueError(f"plugin.yaml 缺少非空字符串字段: {field}")
        if metadata.get(field) != yaml_meta[field]:
            raise ValueError(f"plugin.py PLUGIN_METADATA.{field} 与 plugin.yaml.{field} 不一致")
    # 新建的是 subprocess 草稿，不将此处的入口要求用于已签名的历史包。
    if any(meta.get("execution_mode", "subprocess") != "subprocess" for meta in (yaml_meta, metadata)):
        raise ValueError("此草稿自检只适用于脚手架的 subprocess 插件")
    if not any(isinstance(node, ast.FunctionDef) and node.name == "handle" for node in tree.body):
        raise ValueError("新插件必须提供顶层 handle(operation, payload) 入口")
    validator._validate_plugin_payload(root, package_id, yaml_meta["version"])


def _self_check_template(root: Path, package_id: str, block: dict[str, Any]) -> None:
    required = ("id", "name", "version", "category", "license", "compatible_core")
    missing = [key for key in required if not isinstance(block.get(key), str) or not block[key].strip()]
    if missing:
        raise ValueError(f"template: 块缺少非空字符串字段 {missing}")
    if not validator._COMPATIBLE_CORE_RE.fullmatch(block["compatible_core"]):
        raise ValueError(f"compatible_core 非法 semver 区间: {block['compatible_core']!r}")
    validator._validate_template_payload(root, package_id, block["version"])


def check_draft(root: Path) -> tuple[str, str, str]:
    """Check the scaffold's actual on-disk files, without creating or changing them."""
    if not root.is_dir():
        raise ValueError(f"草稿目录不存在或不是目录: {root}")
    names = {path.name for path in root.iterdir()}
    markers = names & _NON_DRAFT_MARKERS
    if markers:
        raise ValueError(
            f"检测到签名、身份或投稿文件（{', '.join(sorted(markers))}）；不作为未签名草稿检查。"
            "投稿目录请用 tools/validate_submission.py --submission；私下分享包用 OmniCrawler 验签。"
        )
    plugin = bool(names & {"plugin.py", "plugin.yaml"})
    template = "template.yaml" in names
    if plugin == template:
        raise ValueError("请指定单个草稿目录：应有一组 plugin.py/plugin.yaml，或一个 template.yaml")
    kind, config = ("plugin", "plugin.yaml") if plugin else ("template", "template.yaml")
    required = [config, "listing.md"] + (["plugin.py"] if plugin else [])
    for name in required:
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"草稿需要普通文件: {name}")
    with (root / config).open(encoding="utf-8") as stream:
        document = yaml.load(stream, Loader=_DraftLoader)
    if not isinstance(document, dict):
        raise TypeError(f"{config} 须为 YAML 映射")
    block = document if plugin else document.get("template")
    if not isinstance(block, dict):
        raise TypeError("template.yaml 缺少 template: 映射")
    package_id = block.get("id")
    pattern = validator.PLUGIN_ID_RE if plugin else validator.TEMPLATE_ID_RE
    if not isinstance(package_id, str) or not pattern.fullmatch(package_id):
        raise ValueError(f"{config} 的 id 非法")
    version = block.get("version")
    if not isinstance(version, str) or not DRAFT_VERSION_RE.fullmatch(version):
        raise ValueError(f"{config} 的 version 必须是 x.y.z 格式的版本号")
    if plugin:
        _self_check_plugin(root, package_id, block)
    else:
        _self_check_template(root, package_id, block)
    return kind, package_id, version


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="只读复检一个未签名的源码草稿（不验签、不执行）")
    parser.add_argument("directory", type=Path, help="草稿本身的目录，不是其父目录")
    args = parser.parse_args(argv)
    try:
        kind, package_id, version = check_draft(args.directory)
    except (OSError, SyntaxError, ValueError, TypeError, yaml.YAMLError) as exc:
        print(f"[FAIL] 草稿静态自检未通过: {exc}")
        return 1
    print(f"[OK] {kind} {package_id} {version} 草稿静态自检通过；未验签、未投稿、未运行。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
