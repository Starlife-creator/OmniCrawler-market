#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""透明日志 CI 复核（P3-11 路径归一 + P2-5 v2 哈希链重放 + B4-10 组件签名覆盖率）。

- JSON 合法、路径字段无反斜杠（P3-11）；
- v2 条目 prev_hash 链接续、seq 单调、entry_hash 可复算（P2-5）；
- v1 legacy 条目不参与链计算；v2 链之后混入 v1 条目即报 schema 混存。
- ★ B4-10 组件创作者签名覆盖率：每个 `components/**/package.manifest.creator.sig`
  都必须在日志里有对应条目（`package_type=component`，且 `package_manifest_file` /
  `evidence_sha256` / `creator_fingerprint` 与盘上现状逐项一致）。

  补录前实测：36 个组件带创作者签名、日志里 `component` 条目 **0** 条 ——
  `sign_plugin`/`finalize_submission` 写日志而 `sign_component.py` 不写，
  而本脚本当时**只校验格式、不校验覆盖率**，所以这个信任链缺口对 CI 完全隐形。

  证据哈希入判据 ⇒ 「重签了但没写日志」同样会红；否则日志会声称一个盘上
  已不存在的签名。**扫不到任何组件签名时判红**（空集合不得恒绿）。

退出码：0 通过；1 发现违规。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

REGISTRY = Path(__file__).resolve().parents[1]
if str(REGISTRY / "tools") not in sys.path:
    sys.path.insert(0, str(REGISTRY / "tools"))

from catalog_lib.identity import CreatorIdentity, IdentityError
from catalog_lib.transparency import check_transparency_log, verify_transparency_chain

#: 透明日志文件名（市场仓根下）。
LOG_NAME = "signing_transparency.jsonl"

#: 覆盖率判据认的签名轨 —— catalog 的 `creator_package_signature_file` 指向它。
COMPONENT_SIGNATURE_NAME = "package.manifest.creator.sig"
COMPONENT_MANIFEST_NAME = "package.manifest.json"
COMPONENT_IDENTITY_NAME = "creator.identity"

#: 条目必须自报这个 package_type；插件/模板条目不得冒充组件覆盖率。
COMPONENT_PACKAGE_TYPE = "component"

#: 覆盖率比对三元组：清单路径 + 清单证据哈希 + 创作者指纹。
COVERAGE_FIELDS = ("package_manifest_file", "evidence_sha256", "creator_fingerprint")


def load_log_entries(path: Path) -> list[dict[str, Any]]:
    """读出日志中全部映射条目；JSON 非法行交由 `check_transparency_log` 报告。"""
    entries: list[dict[str, Any]] = []
    if not path.is_file():
        return entries
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


def component_signature_files(registry: Path) -> list[Path]:
    """`components/**/package.manifest.creator.sig`（排序，顺序稳定）。"""
    return sorted((registry / "components").glob(f"**/{COMPONENT_SIGNATURE_NAME}"))


def component_evidence(registry: Path) -> list[dict[str, Any]]:
    """每个带创作者签名的组件一条证据记录；字段全部取自盘上文件，不凭空造。

    指纹由 `creator.identity` 的公钥**现场推导**（`CreatorIdentity.from_dict`
    对自称指纹做 fail-closed 比对），清单里的 `creator_fingerprint` 只用于交叉核对。
    """
    records: list[dict[str, Any]] = []
    for signature in component_signature_files(registry):
        directory = signature.parent
        manifest_path = directory / COMPONENT_MANIFEST_NAME
        identity_path = directory / COMPONENT_IDENTITY_NAME
        rel_signature = signature.relative_to(registry).as_posix()
        if not manifest_path.is_file() or not identity_path.is_file():
            records.append(
                {
                    "signature_file": rel_signature,
                    "error": (
                        f"{rel_signature} 缺 {COMPONENT_MANIFEST_NAME} 或 "
                        f"{COMPONENT_IDENTITY_NAME} —— 无法核对日志条目"
                    ),
                }
            )
            continue
        manifest_bytes = manifest_path.read_bytes()
        try:
            manifest = json.loads(manifest_bytes)
            identity = CreatorIdentity.from_dict(
                json.loads(identity_path.read_text(encoding="utf-8"))
            )
        except (json.JSONDecodeError, IdentityError, KeyError, TypeError) as exc:
            records.append(
                {
                    "signature_file": rel_signature,
                    "error": f"{rel_signature} 的清单/身份无法解析: {exc}",
                }
            )
            continue
        records.append(
            {
                "signature_file": rel_signature,
                "package_manifest_file": manifest_path.relative_to(registry).as_posix(),
                "evidence_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
                "creator_fingerprint": identity.key_fingerprint,
                "creator_username": identity.username,
                "package_id": str(manifest.get("package_id") or directory.name),
                "version": str(manifest.get("version") or ""),
                "manifest_creator_fingerprint": str(manifest.get("creator_fingerprint") or ""),
            }
        )
    return records


def coverage_key(record: dict[str, Any]) -> tuple[str, str, str]:
    """证据记录 → 覆盖率三元组。"""
    return (
        str(record["package_manifest_file"]),
        str(record["evidence_sha256"]),
        str(record["creator_fingerprint"]),
    )


def covered_keys(entries: list[dict[str, Any]]) -> set[tuple[str, str, str]]:
    """日志中真正覆盖组件签名的条目集合（非 component 条目一律不算）。"""
    keys: set[tuple[str, str, str]] = set()
    for entry in entries:
        if entry.get("package_type") != COMPONENT_PACKAGE_TYPE:
            continue
        values = tuple(entry.get(field) for field in COVERAGE_FIELDS)
        if all(isinstance(value, str) and value for value in values):
            keys.add((str(values[0]), str(values[1]), str(values[2])))
    return keys


def check_component_signature_coverage(registry: Path) -> list[str]:
    """覆盖率判据：盘上每个组件创作者签名都必须有对应日志条目。

    反向断言：拿掉任一组件的日志条目 ⇒ 必红；扫描面为空 ⇒ 必红（不得恒绿）。
    """
    findings: list[str] = []
    signatures = component_signature_files(registry)
    if not signatures:
        findings.append(
            "扫描面为空：components/** 下没有任何 "
            f"{COMPONENT_SIGNATURE_NAME} —— 覆盖率判据在空集合上恒绿等于没有判据（拒绝）"
        )
        return findings
    covered = covered_keys(load_log_entries(registry / LOG_NAME))
    for record in component_evidence(registry):
        error = record.get("error")
        if error:
            findings.append(str(error))
            continue
        if coverage_key(record) not in covered:
            findings.append(
                f"{record['package_id']} {record['version']} 的创作者签名没有透明日志条目"
                f"（{record['package_manifest_file']}，"
                f"evidence_sha256={str(record['evidence_sha256'])[:16]}…，"
                f"creator={record['creator_fingerprint']}）—— "
                "用 tools/sign_component.py --log 或 --backfill-log 补写"
            )
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="透明日志复核（格式 + v2 哈希链 + 组件创作者签名覆盖率）"
    )
    parser.add_argument(
        "--registry",
        default=str(REGISTRY),
        help="市场仓根目录（默认本工具所在仓根；负样例可指向隔离目录）",
    )
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    registry = Path(args.registry).resolve()
    log = registry / LOG_NAME
    findings = (
        check_transparency_log(log)
        + verify_transparency_chain(log)
        + check_component_signature_coverage(registry)
    )
    if findings:
        print("FAIL transparency log:")
        for finding in findings:
            print(f"  - {finding}")
        return 1
    print("OK transparency log: POSIX 路径、JSON 结构、v2 哈希链与组件签名覆盖率全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
