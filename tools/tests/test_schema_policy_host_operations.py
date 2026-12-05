"""check_plugin_schema_policy 的判据测试（B2-2 宿主操作名双侧相等）。

## 为什么需要

`check_plugin_schema_policy.py` 是一支**独立脚本**（CI 里单步跑），它自己
没有任何测试覆盖 —— 于是「双侧相等」这条断言既无法被验证、也无法被反向断言。
实测：把 `drift_host_op_keys = host_op_keys ^ submission_op_keys` 改成
`= set()` 之后，脚本仍然 EXIT=0（**假守卫**）。

本文件用**真实执行脚本**的方式锁住判据：
- 两侧清单相等 ⇒ EXIT 0；
- 任一侧漂移（键集合 / 每键操作名）⇒ 非 0；
- **空集合判红**：两侧都空时不能因为「相等」而放行。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

MARKET_ROOT = Path(__file__).resolve().parents[2]
TOOLS = MARKET_ROOT / "tools"
POLICY = TOOLS / "check_plugin_schema_policy.py"


def _run_policy() -> subprocess.CompletedProcess[str]:
    """真跑策略脚本。

    ★ 必须显式给子进程 UTF-8 环境（`PYTHONIOENCODING` / `PYTHONUTF8`）：
    Windows 下子进程默认按 cp936 写 stderr，中文报错会变成乱码 ——
    而本文件要断言报错文案。仓库纪律见 `tools/gates/check_subprocess_encoding.py`。
    """
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, str(POLICY)],
        cwd=MARKET_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


def test_policy_passes_on_current_tree() -> None:
    """当前工作树两侧一致 ⇒ EXIT 0。"""
    done = _run_policy()
    assert done.returncode == 0, done.stdout + done.stderr
    assert "host operation map" in done.stdout


@pytest.mark.parametrize(
    ("target", "find", "replace"),
    [
        pytest.param(
            "tools/catalog_lib/common.py",
            '    "exporter": ("exporter.export",),',
            '    "exporter": ("exporter.bogus",),',
            id="value-drift",
        ),
        pytest.param(
            "tools/catalog_lib/common.py",
            '    "source": ("source.seed",),',
            '    "source_drifted": ("source.seed",),',
            id="key-drift",
        ),
        pytest.param(
            "tools/validate_submission.py",
            '    "source": ("source.seed",),',
            '    "source": ("source.seed", "source.extra"),',
            id="submission-value-drift",
        ),
        pytest.param(
            "tools/validate_submission.py",
            '    "view": ("view.describe",),',
            '    "view": ("view.describe",),\n    "bogus_type": ("bogus.op",),',
            id="submission-key-drift",
        ),
    ],
)
def test_policy_fails_when_either_side_drifts(target: str, find: str, replace: str) -> None:
    """任一侧漂移 ⇒ 脚本必须非 0（这是反向断言的**正向**形态）。"""
    path = MARKET_ROOT / target
    original = path.read_bytes()
    text = original.decode("utf-8")
    assert text.count(find) == 1, f"锚点必须恰好出现一次，实际 {text.count(find)} 次"
    path.write_bytes(text.replace(find, replace).encode("utf-8"))
    try:
        done = _run_policy()
    finally:
        path.write_bytes(original)
    assert done.returncode != 0, (
        f"漂移未被检出（假守卫）: {target} {find!r} -> {replace!r}\n{done.stdout}{done.stderr}"
    )
    assert "host_operation" in (done.stdout + done.stderr), (
        "报错必须点明是宿主操作名清单漂移，否则读报告的人无从定位"
    )


def test_policy_rejects_empty_host_operation_map() -> None:
    """两侧都空 ⇒ 「相等」会恒真；必须显式判红。"""
    path = MARKET_ROOT / "tools" / "catalog_lib" / "common.py"
    original = path.read_bytes()
    text = original.decode("utf-8")
    marker = "HOST_OPERATION_BY_PLUGIN_TYPE: dict[str, tuple[str, ...]] = {"
    start = text.index(marker)
    end = text.index("\n}", start) + 2
    path.write_bytes(
        (text[:start] + "HOST_OPERATION_BY_PLUGIN_TYPE: dict[str, tuple[str, ...]] = {}" + text[end:]).encode("utf-8")
    )
    try:
        done = _run_policy()
    finally:
        path.write_bytes(original)
    assert done.returncode != 0, "空集合必须判红（两侧都空会让相等断言恒真）"
    assert "为空" in (done.stdout + done.stderr), "报错必须写明是空集合"
