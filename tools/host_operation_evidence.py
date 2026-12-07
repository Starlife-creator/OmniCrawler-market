# SPDX-License-Identifier: MIT
"""Describe gate 4's static evidence; shared by the two standalone market tools."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

# Only operation-like identifiers belong in a public CI diagnostic. This is a
# display filter, not a filter on the literals/prefixes used to judge coverage.
_DISPLAY_NAME = re.compile(r"[a-zA-Z][a-zA-Z0-9._-]{0,63}")


def _preview(values: frozenset[str]) -> str:
    visible = sorted(value for value in values if _DISPLAY_NAME.fullmatch(value))[:6]
    omitted = len(values) - len(visible)
    if omitted:
        visible.append(f"另有 {omitted} 项未显示")
    return ", ".join(visible)


@dataclass(frozen=True)
class StaticOperationGap:
    expected: tuple[tuple[str, tuple[str, ...]], ...]
    literals: frozenset[str]
    prefixes: frozenset[str]

    def expected_labels(self) -> list[str]:
        return [f"{kind}（宿主发 {'/'.join(names)}）" for kind, names in self.expected]

    def describe(self) -> str:
        observed = []
        if self.literals:
            observed.append(f"比较字面量：{_preview(self.literals)}")
        if self.prefixes:
            observed.append(f"startswith 前缀：{_preview(self.prefixes)}")
        evidence = "；".join(observed) or "未提取到可识别的操作比较"
        return (
            f"AST 静态检查（未运行插件）：{'；'.join(self.expected_labels())} 未匹配"
            f"（每个类型至少匹配一个操作名）。{evidence}。请核对 plugin_types 与 handle() 的分发分支。"
        )


def compare_host_operations(
    extracted: tuple[set[str], set[str]] | None,
    plugin_types: Sequence[str],
    host_operations: Mapping[str, tuple[str, ...]],
) -> StaticOperationGap | None:
    """Only mapped types are judged; one literal or prefix match still suffices."""
    if extracted is None:  # No top-level handle: outside this dispatch check.
        return None
    literals, prefixes = extracted
    missing = []
    for kind in plugin_types:
        normalized = str(kind).strip().casefold()
        operations = host_operations.get(normalized)
        if operations is None:
            continue
        if not any(
            operation in literals or any(operation.startswith(prefix) for prefix in prefixes)
            for operation in operations
        ):
            missing.append((normalized, operations))
    if not missing:
        return None
    return StaticOperationGap(tuple(missing), frozenset(literals), frozenset(prefixes))
