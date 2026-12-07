"""B2-2：宿主操作名覆盖门（门 4）的判据测试。

## 判据

对 ``plugin_types`` 里的每个类型，``handle()`` 的可接受操作字面量集合必须包含
宿主对应操作名里的**至少一个**。

- **至少一个**而不是全部：hook 类型宿主对 10 个事件各注册一次回调，插件只订阅
  其中几个是正常的（对不关心的事件返回 ``{}`` 是合法行为）。
- **空集合判红**：``handle()`` 存在却提不出任何操作字面量（纯动态分发）时拒绝。
- **跟随委托**：``handle`` → ``_handle`` 这类同模块函数调用要一并提取
  （实测 lumen-drift 就是这个形态，只看 handle 本体会**假红**）。
- **合法空结果不是缺口**：本门只做静态覆盖判断，不看返回值。
"""
from __future__ import annotations

import inspect
import textwrap

import pytest
from catalog_lib.common import (
    accepted_operations,
    host_operation_gap,
    missing_host_operations,
)
from validate_submission import (
    HOST_OPERATION_BY_PLUGIN_TYPE as SUBMISSION_HOST_OPERATIONS,
)
from validate_submission import _accepted_operations as submission_accepted_operations
from validate_submission import gate4_host_operation_coverage


def _source(body: str) -> str:
    return textwrap.dedent(body)


# ---------------------------------------------------------------------------
# 提取器
# ---------------------------------------------------------------------------


def test_direct_equality_is_extracted() -> None:
    literals, prefixes = accepted_operations(
        _source(
            """
            def handle(operation, payload):
                if operation == "source.seed":
                    return {"requests": []}
                return {"operation": operation}
            """
        )
    )
    assert "source.seed" in literals
    assert prefixes == set()


def test_membership_and_inequality_are_extracted() -> None:
    literals, _ = accepted_operations(
        _source(
            """
            def handle(operation, payload):
                if operation in ("processor.process", "parser.process"):
                    return {}
                if operation != "exporter.export":
                    return {}
                return {}
            """
        )
    )
    assert {"processor.process", "parser.process", "exporter.export"} <= literals


def test_startswith_prefix_is_extracted() -> None:
    _, prefixes = accepted_operations(
        _source(
            """
            def handle(operation, payload):
                if operation.startswith("hook."):
                    return {}
                return {}
            """
        )
    )
    assert "hook." in prefixes


def test_delegated_helper_is_followed() -> None:
    """lumen-drift 形态：handle 只做 try/return _handle(...)，分支在 _handle 里。"""
    literals, _ = accepted_operations(
        _source(
            """
            def _handle(operation, payload):
                if operation == "view.describe":
                    return {"view": {}}
                if operation == "resource.inventory":
                    return {"count": 0, "items": []}
                return {"handled": False}

            def handle(operation, payload):
                try:
                    return _handle(operation, payload)
                except RuntimeError:
                    return {"view": {}, "message": "失败"}
            """
        )
    )
    assert {"view.describe", "resource.inventory"} <= literals, (
        "跟随委托失败 ⇒ lumen-drift 这类插件会被假红"
    )


def test_delegation_cycle_terminates() -> None:
    """互相调用的两个函数不能让提取器死循环。"""
    literals, _ = accepted_operations(
        _source(
            """
            def _a(operation, payload):
                if operation == "source.seed":
                    return {}
                return _b(operation, payload)

            def _b(operation, payload):
                if operation == "fetcher.fetch":
                    return {}
                return _a(operation, payload)

            def handle(operation, payload):
                return _a(operation, payload)
            """
        )
    )
    assert {"source.seed", "fetcher.fetch"} <= literals


def test_no_handle_returns_none() -> None:
    """契约 1 / in_process 插件没有顶层 handle ⇒ 不归本门管。"""
    assert accepted_operations(
        _source(
            """
            def register(registry):
                pass
            """
        )
    ) is None


# ---------------------------------------------------------------------------
# 判据
# ---------------------------------------------------------------------------


def test_matching_plugin_has_no_gap() -> None:
    gaps, no_evidence = missing_host_operations(
        _source(
            """
            def handle(operation, payload):
                if operation == "processor.process":
                    return {"records": [], "requests": []}
                return {"operation": operation}
            """
        ),
        ["processor"],
    )
    assert gaps == [] and no_evidence == []


def test_plugin_recognising_none_of_host_operations_is_a_gap() -> None:
    """csv-io 形态：只认自定义操作名，宿主发的 exporter.export 一个都不认。"""
    gaps, no_evidence = missing_host_operations(
        _source(
            """
            def handle(operation, payload):
                if operation == "exporter.csv":
                    return {}
                if operation == "processor.csv-parse":
                    return {}
                return {"operation": operation}
            """
        ),
        ["exporter", "processor"],
    )
    assert no_evidence == []
    assert {gap.split("（")[0] for gap in gaps} == {"exporter", "processor"}


def test_hook_needs_only_one_event() -> None:
    """订阅一个事件就算覆盖（宿主对 10 个事件都发，但订阅是可选的）。"""
    gaps, _ = missing_host_operations(
        _source(
            """
            def handle(operation, payload):
                if operation == "hook.before_export":
                    return {}
                return {"operation": operation}
            """
        ),
        ["hook"],
    )
    assert gaps == [], "订阅单个 hook 事件是合法形态，不该判红"


def test_hook_with_zero_recognised_events_is_a_gap() -> None:
    """notify-webhook 形态：只认宿主事件表里没有的 hook.task_finished。"""
    gaps, _ = missing_host_operations(
        _source(
            """
            def handle(operation, payload):
                if operation != "hook.task_finished":
                    return {"operation": operation}
                return {}
            """
        ),
        ["hook"],
    )
    assert gaps and gaps[0].startswith("hook")


def test_dynamic_dispatch_is_fail_closed() -> None:
    """提不出任何字面量（纯动态分发）⇒ 无证据，按 fail-closed 拒绝。"""
    gaps, no_evidence = missing_host_operations(
        _source(
            """
            TABLE = {}

            def handle(operation, payload):
                return TABLE.get(operation, {})
            """
        ),
        ["processor"],
    )
    assert gaps == [] and no_evidence == ["processor"]


def test_unknown_plugin_type_is_not_judged_here() -> None:
    """未知类型由既有的类型白名单门裁决，本门不重复判。"""
    gaps, no_evidence = missing_host_operations(
        _source(
            """
            def handle(operation, payload):
                return {}
            """
        ),
        ["ui"],
    )
    assert gaps == [] and no_evidence == []


# ---------------------------------------------------------------------------
# 投稿器门 4（与 catalog_lib 同判据）
# ---------------------------------------------------------------------------

_LIVE_PROCESSOR = """
def handle(operation, payload):
    if operation == "processor.process":
        return {"records": [], "requests": []}
    return {"operation": operation}
"""

_DEAD_PROCESSOR = """
def handle(operation, payload):
    if operation == "processor.csv-parse":
        return {}
    return {"operation": operation}
"""

_DYNAMIC = """
def handle(operation, payload):
    return {}
"""

_REGISTER_ONLY = """
def register(registry):
    pass
"""


def test_gate4_rejects_dead_plugin(tmp_path) -> None:
    with pytest.raises(ValueError, match="门 4"):
        gate4_host_operation_coverage(
            tmp_path,
            {"plugin_types": ["processor"], "execution_mode": "subprocess"},
            _DEAD_PROCESSOR,
        )


def test_gate4_accepts_live_plugin(tmp_path) -> None:
    gate4_host_operation_coverage(
        tmp_path,
        {"plugin_types": ["processor"], "execution_mode": "subprocess"},
        _LIVE_PROCESSOR,
    )


def test_gate4_skips_in_process(tmp_path) -> None:
    """in_process 走 register(registry)，不经过 handle()。"""
    gate4_host_operation_coverage(
        tmp_path,
        {"plugin_types": ["processor"], "execution_mode": "in_process"},
        _REGISTER_ONLY,
    )


def test_gate4_skips_when_plugin_types_absent(tmp_path) -> None:
    """未声明 plugin_types 时不判：缺省值由主仓 loader 决定，市场侧不能替它编造。"""
    gate4_host_operation_coverage(tmp_path, {"execution_mode": "subprocess"}, _DYNAMIC)


# ---------------------------------------------------------------------------
# 两侧提取器判据等价（防止两套实现漂移）
# ---------------------------------------------------------------------------

_EQUIVALENCE_CASES = {
    "direct": """
        def handle(operation, payload):
            if operation == "source.seed":
                return {}
    """,
    "membership": """
        def handle(operation, payload):
            if operation in ("a", "b"):
                return {}
    """,
    "prefix": """
        def handle(operation, payload):
            if operation.startswith("hook."):
                return {}
    """,
    "delegated": """
        def _h(operation, payload):
            if operation == "view.describe":
                return {}

        def handle(operation, payload):
            return _h(operation, payload)
    """,
    "dynamic": """
        def handle(operation, payload):
            return {}
    """,
    "no-handle": """
        def register(registry):
            pass
    """,
}


@pytest.mark.parametrize("body", list(_EQUIVALENCE_CASES.values()), ids=list(_EQUIVALENCE_CASES))
def test_both_extractors_agree(body: str) -> None:
    """catalog_lib 与 validate_submission 的提取器必须给出同一结果。"""
    source = _source(body)
    left = accepted_operations(source)
    right = submission_accepted_operations(source)
    # Whitespace in the fixture must not turn every example into a SyntaxError / None.
    if "def handle(" not in source:
        assert left is right is None
        return
    assert left is not None and right is not None
    assert left[0] == right[0], f"字面量集合不一致: {left[0]} vs {right[0]}"
    assert left[1] == right[1], f"前缀集合不一致: {left[1]} vs {right[1]}"


def test_submission_map_is_not_empty() -> None:
    """空表会让门 4 的判据恒真 —— 必须判红。"""
    assert SUBMISSION_HOST_OPERATIONS
    for plugin_type, operations in SUBMISSION_HOST_OPERATIONS.items():
        assert operations, f"{plugin_type} 的操作名列表为空"


# ---------------------------------------------------------------------------
# 严重度分级守卫：已发布降级成 warning **不得**连带把新投稿也降级
# ---------------------------------------------------------------------------
#
# 维护者 2026-12-05 裁定：已发布插件的缺口判 warning（修它要重签整包，是内容
# 决策，不该由门禁替维护者决定何时做，也不该阻塞市场仓其他工作），
# **新投稿仍判 error**（不许再带这个缺口进来）。
#
# 这条守卫防的是「降级被误当成这条判据可以不管」：
# 有人看到已发布路径是 warning，顺手把投稿路径也改成 warning —— 本条必须红。


def test_new_submission_path_still_raises_on_gap(tmp_path) -> None:
    """新投稿路径必须 fail-closed（error），不是 warning。"""
    with pytest.raises(ValueError, match="门 4"):
        gate4_host_operation_coverage(
            tmp_path,
            {"plugin_types": ["exporter", "processor"], "execution_mode": "subprocess"},
            _DEAD_PROCESSOR,
        )


def test_new_submission_path_still_raises_on_dynamic_dispatch(tmp_path) -> None:
    """无证据（纯动态分发）在投稿路径同样是 error。"""
    with pytest.raises(ValueError, match="门 4"):
        gate4_host_operation_coverage(
            tmp_path,
            {"plugin_types": ["processor"], "execution_mode": "subprocess"},
            _DYNAMIC,
        )


def test_published_path_downgrade_does_not_silence_new_submissions(tmp_path) -> None:
    """已发布降级成 warning 时，**新投稿**路径仍必须 raise。

    ★ 行为断言而非字符串匹配：真实调用 ``gate4_host_operation_coverage``，
    确认它对「不认宿主操作」的插件**抛异常**。

    为什么不能只做 ``inspect.getsource`` 字符串匹配：那种守卫在有人把
    ``raise ValueError`` 换成另一个名字的 raise（或换一种 warning 写法）时
    仍可能绿，而行为已经变了。
    """
    with pytest.raises(ValueError):
        gate4_host_operation_coverage(
            tmp_path,
            {"plugin_types": ["processor"], "execution_mode": "subprocess"},
            _DEAD_PROCESSOR,
        )


def test_published_path_records_gap_without_raising(tmp_path) -> None:
    """已发布路径（schema._entry_from_yaml）必须**记台账而不抛**。

    ★ 行为断言：真实构造一个最小注册表，跑 ``build_catalog``，确认
    ① 不抛异常（不阻塞市场仓其他工作）、② 缺口进了 ``HOST_OPERATION_GAPS``。
    """
    from catalog_lib.build import build_catalog
    from catalog_lib.schema import HOST_OPERATION_GAPS

    plugin_dir = tmp_path / "plugins" / "dead-demo"
    plugin_dir.mkdir(parents=True)
    source = 'raise AssertionError("fixture must not be imported")\n' + _DEAD_PROCESSOR
    (plugin_dir / "plugin.py").write_text(source, encoding="utf-8")
    (plugin_dir / "listing.md").write_text("# demo\n", encoding="utf-8")
    # build_catalog checks presence here. No actual key or signing is needed.
    (plugin_dir / "plugin.py.sig").write_bytes(b"fixture")
    authors = tmp_path / "authors"
    authors.mkdir()
    (authors / "nobody.yaml").write_text("username: nobody\nfingerprint: mock\n", encoding="utf-8")
    manifest = {
        "id": "dead-demo",
        "author_fingerprint": "mock",
        "name": "Dead Demo",
        "version": "1.0.0",
        "publisher": "nobody",
        "category": "processor",
        "summary": "demo",
        "description_file": "plugins/dead-demo/listing.md",
        "plugin_file": "plugins/dead-demo/plugin.py",
        "signature_file": "plugins/dead-demo/plugin.py.sig",
        "signature_algorithm": "ed25519",
        "permissions": [],
        "compatible_core": ">=1.0.0",
        "license": "MIT",
        "plugin_types": ["processor"],
    }
    import yaml

    (plugin_dir / "plugin.yaml").write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )

    HOST_OPERATION_GAPS.clear()
    try:
        catalog = build_catalog(tmp_path)
        assert [entry["id"] for entry in catalog["plugins"]] == ["dead-demo"]
        [warning] = HOST_OPERATION_GAPS
    finally:
        HOST_OPERATION_GAPS.clear()
    assert "dead-demo@1.0.0 (plugins/dead-demo/plugin.py)" in warning
    assert "processor（宿主发 processor.process）" in warning
    assert "比较字面量：processor.csv-parse" in warning
    assert "AST 静态检查（未运行插件）" in warning

    with pytest.raises(ValueError, match="门 4，拒绝投稿") as failure:
        gate4_host_operation_coverage(plugin_dir, manifest, source)
    error = str(failure.value)
    assert str(plugin_dir / "plugin.py") in error and "版本 1.0.0" in error
    assert warning.split(": ", 1)[1] in error  # Same evidence, but still an error for new code.


def test_dynamic_mock_can_run_while_static_submission_still_rejects(tmp_path) -> None:
    # Runtime evidence is for this small local fixture only, not any market package.
    def handle(operation, payload):
        handlers = {"processor.process": lambda: {"records": [payload]}}
        return handlers[operation]()

    assert handle("processor.process", {"id": 1}) == {"records": [{"id": 1}]}
    source = _source(inspect.getsource(handle))
    with pytest.raises(ValueError, match="门 4，拒绝投稿") as failure:
        gate4_host_operation_coverage(tmp_path, {"plugin_types": ["processor"]}, source)
    message = str(failure.value)
    assert "AST 静态检查（未运行插件）" in message
    assert "processor（宿主发 processor.process）" in message
    assert "未提取到可识别的操作比较" in message
    assert "零产出" not in message


def test_report_separates_prefixes_and_only_unmatched_declared_types() -> None:
    finding = host_operation_gap(_source("""
        def handle(op, payload):
            if op.startswith("hook.") or op == "old.process":
                return {}
    """), ["hook", "Processor", "ui"])
    assert finding is not None
    assert finding.expected_labels() == ["processor（宿主发 processor.process）"]
    assert "比较字面量：old.process；startswith 前缀：hook." in finding.describe()


def test_observed_preview_is_sorted_and_bounded_without_changing_the_gate() -> None:
    values = ("z", "a", "b", "c", "d", "e", "f", "two lines\nof prose", "x" * 100)
    source = f"def handle(op, payload):\n    if op in {values!r}: return {{}}"
    finding = host_operation_gap(source, ["parser"])
    assert finding is not None
    assert finding.literals == frozenset(values)  # Display limits must not filter evidence.
    message = finding.describe()
    assert "比较字面量：a, b, c, d, e, f, 另有 3 项未显示" in message
    assert "two lines" not in message and "x" * 100 not in message
