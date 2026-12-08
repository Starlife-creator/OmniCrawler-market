#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Create a minimal, schema-aligned plugin or template submission skeleton.

只生成未签名的本地源码草稿；自检仅覆盖载荷与字段，不代表投稿验签、安装或业务运行成功。
草稿不进入 submissions/。创作者签名包及投稿目录由主仓签名/投稿流程产出。

用法：
  python tools/new_submission.py plugin my-fetcher "我的采集器" 1.0.0 \
      --summary "一句话说明" --license MIT
  python tools/new_submission.py template social/market/foo "示例模板" 1.0.0 --summary "模板用途"
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REGISTRY = Path(__file__).resolve().parents[1]
if str(REGISTRY / "tools") not in sys.path:
    sys.path.insert(0, str(REGISTRY / "tools"))

import yaml
from catalog_lib.common import LICENSE_ALLOWLIST
from check_draft import DRAFT_VERSION_RE, check_draft
from validate_submission import PLUGIN_ID_RE, TEMPLATE_ID_RE

_MIN_CORE = "0.11.2"


def _write_readme(root: Path, kind: str, package_id: str, name: str, summary: str) -> None:
    path = f"submissions/{kind}s/{{创作者指纹}}/{package_id}"
    (root / "README.md").write_text(
        f"# {name}\n\n{summary}\n\n这是未签名的源码草稿，不是可投稿或安装的签名包。\n\n"
        "1. 阅读市场仓库根目录的 `CATALOG_SCHEMA.md` 与 `CONTRIBUTING.md`，补全实现、说明和测试。\n"
        "2. 编辑后，从市场仓库根目录只读复检草稿；如用了 `--out`，换成实际草稿目录：\n\n"
        f'```bash\npython tools/check_draft.py "market-drafts/{kind}s/{package_id}"\n```\n\n'
        "3. 用 OmniCrawler 的创作者流程完成签名；若要投稿，再生成包含 `submission.json` 的投稿目录。\n"
        "4. 从市场仓库根目录运行以下命令，把 `{创作者指纹}` 换成实际目录名：\n\n"
        f'```bash\npython tools/validate_submission.py --submission "{path}"\n```\n',
        encoding="utf-8", newline="\n",
    )


def _render_plugin(
    package_id: str, name: str, version: str,
    summary: str, license_id: str, root: Path,
) -> None:
    plugin_py = f'''"""契约 2 的 source 插件草稿。默认不产生请求。

TODO: 完成实现。契约与审核要求见仓库根 CATALOG_SCHEMA.md、CONTRIBUTING.md；
subprocess 隔离下仅经 omnicrawler_sdk 能力代理访问宿主，禁止 import 宿主核心。
"""
from __future__ import annotations

from typing import Any

PLUGIN_METADATA = {{
    "name": {package_id!r},
    "version": {version!r},
    "license": {license_id!r},
    "plugin_types": ["source"],
    "permissions": [],
    "domains": [],
    "input_files": [],
    "dependencies": [],
    "required_capabilities": {{}},
    "execution_mode": "subprocess",
    "state_schema_version": 1,
    "min_core_version": "{_MIN_CORE}",
    "description": {summary!r},
}}


def handle(operation: str, payload: dict[str, Any]) -> dict[str, Any]:
    if operation == "source.seed":
        # TODO: 按业务规则从 payload 构造请求描述；草稿不访问网络。
        return {{"requests": []}}
    return {{"handled": False}}
'''
    plugin_yaml = {
        "id": package_id,
        "name": name,
        "version": version,
        "category": "utility",
        "summary": summary,
        "license": license_id,
        "compatible_core": f">={_MIN_CORE}",
        "plugin_types": ["source"],
        "permissions": [],
        "execution_mode": "subprocess",
        "domains": [],
        "input_files": [],
        "dependencies": [],
        "required_capabilities": {},
        "state_schema_version": 1,
        "tags": [],
    }
    (root / "plugin.py").write_text(plugin_py, encoding="utf-8", newline="\n")
    (root / "plugin.yaml").write_text(
        yaml.safe_dump(plugin_yaml, allow_unicode=True, sort_keys=False),
        encoding="utf-8", newline="\n",
    )
    (root / "listing.md").write_text(f"# {name}\n\n{summary}\n", encoding="utf-8", newline="\n")
    _write_readme(root, "plugin", package_id, name, summary)
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests" / "test_contract.py").write_text(
        "\"\"\"契约占位：补齐插件行为与最小权限/依赖声明的回归用例。\"\"\"\n",
        encoding="utf-8", newline="\n",
    )


def _render_template(
    package_id: str, name: str, version: str,
    summary: str, license_id: str, root: Path,
) -> None:
    block = {
        "id": package_id,
        "name": name,
        "version": version,
        "category": "general",
        "description": summary,
        "publisher": "",
        "author_fingerprint": "",
        "license": license_id,
        "min_core_version": _MIN_CORE,
        "compatible_core": f">={_MIN_CORE}",
        "tags": [],
        "verified_at": "",
    }
    document = {
        "template_version": 1,
        "project": {"name": package_id},
        "source": {"kind": "static_html", "seeds": []},
        "template": block,
    }
    (root / "template.yaml").write_text(
        yaml.safe_dump(document, allow_unicode=True, sort_keys=False),
        encoding="utf-8", newline="\n",
    )
    (root / "listing.md").write_text(f"# {name}\n\n{summary}\n", encoding="utf-8", newline="\n")
    _write_readme(root, "template", package_id, name, summary)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="创建并静态自检未签名的插件/模板源码草稿")
    parser.add_argument("kind", choices=["plugin", "template"])
    parser.add_argument("package_id")
    parser.add_argument("name")
    parser.add_argument("version")
    parser.add_argument("--summary", default="")
    parser.add_argument("--license", default="MIT", choices=sorted(LICENSE_ALLOWLIST))
    parser.add_argument("--out", default=None, help="草稿输出目录（默认 market-drafts/<kind>s/<id>）")
    args = parser.parse_args(argv)

    id_pattern = PLUGIN_ID_RE if args.kind == "plugin" else TEMPLATE_ID_RE
    if not id_pattern.fullmatch(args.package_id):
        print(f"[FAIL] 非法包 ID（{id_pattern.pattern}）: {args.package_id}")
        return 2
    if not DRAFT_VERSION_RE.fullmatch(args.version):
        print(f"[FAIL] 版本必须是 SemVer x.y.z: {args.version}")
        return 2
    if not args.summary.strip():
        print("[FAIL] 必须提供 --summary 一句话说明")
        return 2

    root = Path(args.out) if args.out else (
        REGISTRY / "market-drafts" / f"{args.kind}s" / args.package_id
    )
    if root.exists():
        print(f"[FAIL] 目录已存在，拒绝覆盖: {root}")
        return 2
    root.mkdir(parents=True)

    try:
        if args.kind == "plugin":
            _render_plugin(
                args.package_id, args.name, args.version,
                args.summary.strip(), args.license, root,
            )
        else:
            _render_template(
                args.package_id, args.name, args.version,
                args.summary.strip(), args.license, root,
            )
        if check_draft(root) != (args.kind, args.package_id, args.version):
            raise ValueError("生成的草稿类型、ID 或版本与命令行输入不一致")
    except (ValueError, TypeError, SyntaxError, OSError, yaml.YAMLError) as exc:
        import shutil
        shutil.rmtree(root, ignore_errors=True)
        print(f"[FAIL] 脚手架自检未通过，已回滚: {exc}")
        return 1

    print(f"[OK] 已生成 {args.kind} 源码草稿（仅静态自检，未签名、未投稿）: {root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
