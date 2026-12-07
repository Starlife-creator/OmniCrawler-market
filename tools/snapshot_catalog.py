#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""P1-2 离线快照工具：导出自包含快照、复核签名与新鲜度（市场仓侧）。

用法：
  python tools/snapshot_catalog.py export --dest /tmp/market-snapshot [--registry 本地市场目录]
  python tools/snapshot_catalog.py verify --snapshot /tmp/market-snapshot \
      [--max-age-hours 720] [--require-fresh]

缺 catalog.json.sig 或签名无效即 fail-closed 拒绝；陈旧默认告警，--require-fresh 阻断。
主仓内置 market/ 捆绑快照打包流程属跨仓主仓侧配套。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REGISTRY = Path(__file__).resolve().parents[1]
if str(REGISTRY / "tools") not in sys.path:
    sys.path.insert(0, str(REGISTRY / "tools"))

from catalog_lib.snapshot import DEFAULT_MAX_AGE_HOURS, export_snapshot, verify_snapshot


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="离线快照导出与签名/新鲜度复核")
    sub = parser.add_subparsers(dest="command", required=True)

    export = sub.add_parser("export", help="从本地市场目录复制快照，不下载组件上游构件")
    export.add_argument("--dest", required=True, help="新目录或空目录，不合并到旧快照")
    export.add_argument("--registry", type=Path, default=REGISTRY, help="本地市场源目录（默认本仓库根）")

    verify = sub.add_parser("verify", help="复核目录签名、新鲜度与组件本地材料是否齐备")
    verify.add_argument("--snapshot", required=True, help="快照目录")
    verify.add_argument("--max-age-hours", type=float, default=DEFAULT_MAX_AGE_HOURS)
    verify.add_argument(
        "--require-fresh", action="store_true", help="陈旧快照直接阻断（默认仅告警）"
    )

    args = parser.parse_args(argv)
    if args.command == "export":
        try:
            dest = export_snapshot(args.registry, Path(args.dest))
        except (OSError, ValueError, TypeError) as exc:
            print(f"[FAIL] 快照导出失败: {exc}")
            return 1
        print(f"[OK] 离线快照已导出: {dest}（已复制本地材料，未下载上游构件；请用 verify 复核）")
        return 0

    ok, findings = verify_snapshot(
        Path(args.snapshot),
        max_age_hours=args.max_age_hours,
        require_fresh=args.require_fresh,
    )
    for finding in findings:
        print(f"[{'WARN' if finding.startswith('warning: ') else 'FAIL'}] {finding.removeprefix('warning: ')}")
    if ok:
        print(f"[OK] 目录签名有效，已索引的组件本地文件齐备（{len(findings)} 条告警；不代表已安装或运行）")
        return 0
    print("[FAIL] 快照复核未通过，请查看上面的原因")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
