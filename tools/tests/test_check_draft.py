"""Exercise the author's edit/check/fix loop using only locally generated unsigned files."""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import check_draft
import new_submission
import pytest
import validate_submission
import yaml

TOOLS = Path(__file__).resolve().parents[1]


def _run(tmp: Path, script: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(TOOLS / script), *args], cwd=tmp, capture_output=True,
        encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=15, check=False,
    )


def _snapshot(root: Path) -> dict[str, tuple[bytes, int]]:
    return {
        p.relative_to(root).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
        for p in root.rglob("*") if p.is_file()
    }


@pytest.mark.parametrize(("kind", "package_id"), [
    ("plugin", "demo-source"), ("template", "social/market/demo"),
])
def test_cli_can_recheck_after_each_edit_without_importing_or_writing(
    tmp_path: Path, kind: str, package_id: str,
) -> None:
    root = tmp_path / "我的源码 draft"  # No kind/ID convention: --out can be anywhere.
    created = _run(
        tmp_path, "new_submission.py", kind, package_id, "名称", "1.0.0",
        "--summary", "用途", "--out", root.name,
    )
    assert created.returncode == 0, (created.stdout, created.stderr)
    if kind == "plugin":
        config = root / "plugin.py"
        good = config.read_text(encoding="utf-8") + '\nraise AssertionError("never import the draft")\n'
        bad = good.replace("source.seed", "unknown.operation")
        error = "门 4"
    else:
        config = root / "template.yaml"
        document = yaml.safe_load(config.read_text(encoding="utf-8"))
        document["source"]["seeds"] = ["https://feed.example.invalid/data"]
        bad = yaml.safe_dump(document)
        document["template"]["domains"] = ["feed.example.invalid"]
        good = yaml.safe_dump(document)
        error = "seed host"
    for content, code, report in (
        (bad, 1, error), (good, 0, f"{kind} {package_id} 1.0.0 草稿静态自检通过"),
    ):
        config.write_text(content, encoding="utf-8")
        snapshot = _snapshot(root)
        result = _run(tmp_path, "check_draft.py", root.name)
        assert result.returncode == code, (result.stdout, result.stderr)
        assert report in result.stdout
        assert ("未验签、未投稿、未运行" in result.stdout) == (code == 0)
        assert ("[OK]" in result.stdout) == (code == 0)
        assert _snapshot(root) == snapshot


@pytest.fixture
def draft(tmp_path: Path) -> Path:
    root = tmp_path / "draft"
    assert new_submission.main([
        "plugin", "demo-source", "名称", "1.0.0", "--summary", "用途", "--out", str(root),
    ]) == 0
    return root


@pytest.mark.parametrize("marker", [
    "submission.json", "creator.identity", "package.manifest.json", "package.manifest.creator.sig",
    "package.manifest.maintainer.sig", "creator.sig", "plugin.py.sig", "template.yaml.sig",
])
def test_even_a_partial_submission_never_gets_a_draft_pass(
    draft: Path, marker: str, capsys: pytest.CaptureFixture[str],
) -> None:
    (draft / marker).touch()  # Empty dummy files, not signatures or identities.
    capsys.readouterr()
    assert check_draft.main([str(draft)]) == 1
    output = capsys.readouterr().out
    assert marker in output and "--submission" in output and "[OK]" not in output


def test_no_recursion_or_guessing_kind_and_clear_missing_file(
    draft: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    capsys.readouterr()
    for path in (tmp_path / "no-such-draft", tmp_path):
        assert check_draft.main([str(path)]) == 1
    (draft / "template.yaml").touch()  # Ambiguous, do not silently prefer plugin.
    assert check_draft.main([str(draft)]) == 1
    (draft / "template.yaml").unlink()
    (draft / "plugin.py").unlink()
    assert check_draft.main([str(draft)]) == 1
    output = capsys.readouterr().out
    assert "单个草稿" in output and "普通文件: plugin.py" in output and "[OK]" not in output


@pytest.mark.parametrize(("value", "error"), [
    ([], "YAML 映射"), ({"id": "invalid id"}, "id 非法"), ({"id": "demo", "version": 1}, "version"),
])
def test_malformed_metadata_never_prints_ok(
    draft: Path, capsys: pytest.CaptureFixture[str], value: object, error: str,
) -> None:
    (draft / "plugin.yaml").write_text(yaml.safe_dump(value), encoding="utf-8")
    capsys.readouterr()
    assert check_draft.main([str(draft)]) == 1
    output = capsys.readouterr().out
    assert error in output and "[OK]" not in output


def test_template_author_can_find_and_fix_shadowed_params(tmp_path: Path) -> None:
    root = tmp_path / "模板 draft"
    created = _run(
        tmp_path, "new_submission.py", "template", "demo/metrics", "Demo", "1.0.0",
        "--summary", "Offline", "--out", root.name,
    )
    assert created.returncode == 0, created.stderr
    config = root / "template.yaml"
    metadata = yaml.safe_load(config.read_text(encoding="utf-8"))["template"]
    metadata["domains"] = ["data.example.invalid"]
    footer = yaml.safe_dump({"project": {"name": "demo"}, "template": metadata}, allow_unicode=True)
    # The two seed maps may share keys. Explicitly overriding a merged default is valid.
    head = (
        "source:\n  kind: rest\n  seeds:\n"
        "    - &first {url: https://data.example.invalid/a}\n"
        "    - {<<: *first, url: https://data.example.invalid/b}\n"
    )
    config.write_text(head + "  params: {limit: 10}\n  params: {language: en}\n" + footer, encoding="utf-8")
    # The regular safe reader used by the host silently discards the first parameter map.
    assert yaml.safe_load(config.read_text(encoding="utf-8"))["source"]["params"] == {"language": "en"}
    before = _snapshot(root)
    failed = _run(tmp_path, "check_draft.py", root.name)
    assert failed.returncode == 1 and "[OK]" not in failed.stdout, (failed.stdout, failed.stderr)
    assert "template.yaml" in failed.stdout and "首次在第 6 行第 3 列，再次在第 7 行第 3 列" in failed.stdout
    assert "language" not in failed.stdout and "limit" not in failed.stdout
    assert _snapshot(root) == before

    config.write_text(head + "  params: {limit: 10, language: en}\n" + footer, encoding="utf-8")
    before = _snapshot(root)
    result = _run(tmp_path, "check_draft.py", root.name)
    assert result.returncode == 0 and "未验签、未投稿、未运行" in result.stdout, (result.stdout, result.stderr)
    assert yaml.safe_load(config.read_text(encoding="utf-8"))["source"]["params"] == {"limit": 10, "language": "en"}
    assert _snapshot(root) == before


@pytest.mark.parametrize(("snippet", "locations"), [
    ("summary: &key 'id'\nid: first\n*key : second\n", "第 2 行第 1 列，再次在第 3 行第 1 列"),
    ("{name: first, 'name': second}\n", "第 1 行第 2 列，再次在第 1 行第 15 列"),
    ("{true: first, 1: second}\n", "第 1 行第 2 列，再次在第 1 行第 15 列"),
])
def test_plugin_yaml_uses_actual_keys_and_marks_each_occurrence(
    draft: Path, capsys: pytest.CaptureFixture[str], snippet: str, locations: str,
) -> None:
    (draft / "plugin.yaml").write_text(snippet, encoding="utf-8")
    capsys.readouterr()
    assert check_draft.main([str(draft)]) == 1
    output = capsys.readouterr().out
    assert "plugin.yaml" in output and locations in output and "[OK]" not in output


@pytest.mark.parametrize(("kind", "package_id"), [("plugin", "my-metrics"), ("template", "demo/metrics")])
def test_cli_checks_intersection_of_core_version_constraints(tmp_path: Path, kind: str, package_id: str) -> None:
    root = tmp_path / "version draft"
    created = _run(
        tmp_path, "new_submission.py", kind, package_id, "Demo", "1.0.0",
        "--summary", "Offline", "--out", root.name,
    )
    assert created.returncode == 0, (created.stdout, created.stderr)
    configs = [root / ("template.yaml" if kind == "template" else "plugin.yaml")]
    originals = {p: p.read_text(encoding="utf-8") for p in configs}
    for declared, expected_code in (
        (">1.3.0,<=1.3.0", 1), (">=2.0.0,^1.5.0", 1), (">=1.3.0-rc.2,<1.3.0", 0),
    ):
        for path, original in originals.items():
            assert ">=0.11.2" in original
            path.write_text(original.replace(">=0.11.2", declared), encoding="utf-8")
        before = _snapshot(root)
        result = _run(tmp_path, "check_draft.py", root.name)
        assert result.returncode == expected_code, (result.stdout, result.stderr)
        if expected_code:
            assert "[OK]" not in result.stdout
            assert "compatible_core" in result.stdout and "没有满足全部条件的版本" in result.stdout
        else:
            assert "未验签、未投稿、未运行" in result.stdout
        assert _snapshot(root) == before


@pytest.mark.parametrize(("bad_header", "reason"), [
    ("def handle(operation, *, payload):", "最多接收 1 个位置参数"),
    ("def handle(operation, **kwargs):", "最多接收 1 个位置参数"),
    ("def handle(operation, data, context):", "至少需要 3 个位置参数"),
    ("def handle(operation, data, *, context):", "必填的仅限关键字参数"),
    ("async def handle(operation, data):", "宿主不会 await"),
])
def test_author_can_find_and_fix_an_uncallable_entry(
    tmp_path: Path, bad_header: str, reason: str,
) -> None:
    root = tmp_path / "源码 draft"
    created = _run(
        tmp_path, "new_submission.py", "plugin", "demo-source", "Demo", "1.0.0",
        "--summary", "Offline", "--out", root.name,
    )
    assert created.returncode == 0, (created.stdout, created.stderr)
    entry = root / "plugin.py"
    original = entry.read_text(encoding="utf-8") + '\nraise AssertionError("never import the draft")\n'
    line, = [line for line in original.splitlines() if line.startswith("def handle(")]
    lineno = original.splitlines().index(line) + 1
    # The body still compares "source.seed"; dispatch evidence alone is not callability.
    for header, expected_code in [
        (bad_header, 1),
        ("def handle(operation, data, /, extra=None, *, context=None):", 0),
    ]:
        entry.write_text(original.replace(line, header), encoding="utf-8")
        before = _snapshot(root)
        result = _run(tmp_path, "check_draft.py", root.name)
        assert result.returncode == expected_code, (result.stdout, result.stderr)
        if expected_code:
            assert f"plugin.py:{lineno}" in result.stdout and "只传两个位置参数" in result.stdout
            assert reason in result.stdout and "[OK]" not in result.stdout
        else:
            assert "[OK]" in result.stdout and "未验签、未投稿、未运行" in result.stdout
        assert _snapshot(root) == before


def test_optional_varargs_and_opaque_decorators_are_not_assumed_to_break_the_call(draft: Path) -> None:
    entry = draft / "plugin.py"
    original = entry.read_text(encoding="utf-8")
    line, = [line for line in original.splitlines() if line.startswith("def handle(")]
    for replacement in (
        "def handle(operation, *rest):",
        (
            "def adapt(fn):\n    def call(op, payload):\n        return fn(op)\n    return call\n"
            "@adapt\ndef handle(operation):"
        ),
    ):
        entry.write_text(original.replace(line, replacement), encoding="utf-8")
        assert check_draft.check_draft(draft) == ("plugin", "demo-source", "1.0.0")


def test_shared_submission_payload_check_keeps_legacy_and_in_process_paths(draft: Path) -> None:
    entry = draft / "plugin.py"
    original = entry.read_text(encoding="utf-8")
    line, = [line for line in original.splitlines() if line.startswith("def handle(")]
    # This call is just the payload check, not a substitute for verifying a submission.
    uncallable = original.replace(line, "def handle(operation, *, data):")
    entry.write_text(uncallable, encoding="utf-8")
    with pytest.raises(ValueError, match="只传两个位置参数"):
        validate_submission._validate_plugin_payload(draft, "demo-source", "1.0.0")
    for compatible in (
        original.replace("def handle(", "def register("),
        uncallable.replace('"execution_mode": "subprocess"', '"execution_mode": "in_process"'),
    ):
        entry.write_text(compatible, encoding="utf-8")
        validate_submission._validate_plugin_payload(draft, "demo-source", "1.0.0")


def test_runtime_id_is_not_the_display_name_and_ranges_are_yaml_only(draft: Path) -> None:
    path = draft / "plugin.py"
    source = path.read_text("utf-8")
    runtime = validate_submission._plugin_metadata(ast.parse(source))
    yaml_meta = yaml.safe_load((draft / "plugin.yaml").read_text("utf-8"))
    assert runtime["name"] == yaml_meta["id"] == "demo-source"
    assert yaml_meta["name"] == "名称" and "compatible_core" not in runtime
    assert yaml_meta["compatible_core"] == ">=" + runtime["min_core_version"]
    assert check_draft.check_draft(draft) == ("plugin", "demo-source", "1.0.0")

    # Neither renaming a label nor old copied range syntax may substitute a runtime identity.
    for before, after, message in [
        ("'demo-source'", "'wrong-id'", "plugin.yaml.id"),
        ('"min_core_version": "0.11.2"', '"compatible_core": ">=0.11.2"', "不是宿主字段"),
    ]:
        assert before in source
        path.write_text(source.replace(before, after), "utf-8")
        with pytest.raises(ValueError, match=message):
            check_draft.check_draft(draft)


def test_scaffold_actual_host_static_metadata_when_companion_is_installed(draft: Path) -> None:
    # The market has no runtime dependency on the host. Its standalone CI still runs all
    # schema/consumer-shape tests; an integrated checkout also exercises the actual constructor.
    host = pytest.importorskip("omnicrawler.plugins.plugin_preflight")
    path = draft / "plugin.py"
    metadata = host._static_plugin_metadata(path, path.read_text(encoding="utf-8"))
    assert (metadata.name, metadata.min_core_version, metadata.execution_mode) == ("demo-source", "0.11.2", "subprocess")


@pytest.mark.parametrize(("lower", "upper", "advertised", "message"), [
    ("1.2.0", "", ">=1.2.0,<2.0.0", None),
    ("1.2.0", "", "^1.4.0", None),                    # narrower market tested range is valid
    ("1.2.0", "2.0.0", ">1.2.0,<2.0.0", None),       # exclusive endpoints remain market-only
    ("1.2.0", "1.3.0", ">=1.2.0,<1.3.1-0", None),   # first SemVer after the inclusive maximum
    ("1.3.0-rc.1", "", ">=1.3.0", "稳定版本号"),
    ("1.2.0", "", ">=1.1.0", "低于运行时"),
    ("1.2.0", "", "<2.0.0", "低于运行时"),
    ("1.2.0", "1.3.0", ">=1.2.0", "高于运行时"),
    ("1.2.0", "1.3.0", ">=1.2.0,<=1.4.0", "高于运行时"),
    ("1.3.0", "1.2.0", ">=1.3.0", "不能高于"),
    (">=1.2.0", "", ">=1.2.0", "min_core_version 非法"),
])
def test_market_range_cannot_overpromise_runtime_bounds(lower, upper, advertised, message):
    py = {"min_core_version": lower, "max_core_version": upper}
    manifest = {"compatible_core": advertised}
    if message is None:
        check_draft._check_plugin_core(py, manifest)
    else:
        with pytest.raises(ValueError, match=message):
            check_draft._check_plugin_core(py, manifest)


def test_omitted_runtime_bounds_use_the_host_default():
    check_draft._check_plugin_core({}, {"compatible_core": ">=0.11.2"})
    with pytest.raises(ValueError, match="低于运行时"):
        check_draft._check_plugin_core({}, {"compatible_core": ">=0.0.0"})
