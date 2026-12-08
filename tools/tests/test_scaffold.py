"""P2-9：脚手架对齐 schema、产物先过门1/门3 自检；非法输入落盘前回滚。"""
from __future__ import annotations

import ast
from pathlib import Path

import check_draft
import new_submission
import pytest
import yaml
from finalize_submission import _metadata as read_market_metadata


def test_plugin_scaffold_generated_and_self_checked(tmp_path: Path) -> None:
    out = tmp_path / "plugin"
    code = new_submission.main([
        "plugin", "demo-fetcher", "演示采集器", "1.0.0",
        "--summary", "演示最小骨架", "--out", str(out),
    ])
    assert code == 0
    assert (out / "plugin.py").is_file()
    assert (out / "plugin.yaml").is_file()
    assert (out / "listing.md").is_file()
    assert (out / "tests" / "test_contract.py").is_file()


def test_template_scaffold_generated_and_self_checked(tmp_path: Path) -> None:
    out = tmp_path / "template"
    code = new_submission.main([
        "template", "social/market/demo", "演示模板", "1.0.0",
        "--summary", "演示模板骨架", "--out", str(out),
    ])
    assert code == 0
    assert (out / "template.yaml").is_file()
    assert (out / "listing.md").is_file()


def test_scaffold_rejects_existing_directory(tmp_path: Path) -> None:
    out = tmp_path / "plugin"
    out.mkdir()
    code = new_submission.main([
        "plugin", "demo-fetcher", "演示采集器", "1.0.0",
        "--summary", "x", "--out", str(out),
    ])
    assert code == 2


@pytest.mark.parametrize("bad_id", ["Demo", "social//market", "1demo"])
def test_scaffold_rejects_invalid_id(tmp_path: Path, bad_id: str) -> None:
    code = new_submission.main([
        "plugin", bad_id, "演示", "1.0.0", "--summary", "x", "--out", str(tmp_path / "x"),
    ])
    assert code == 2


def test_scaffold_rejects_missing_summary(tmp_path: Path) -> None:
    code = new_submission.main([
        "plugin", "demo-fetcher", "演示", "1.0.0", "--out", str(tmp_path / "x"),
    ])
    assert code == 2


def test_scaffold_rejects_non_semver_version(tmp_path: Path) -> None:
    code = new_submission.main([
        "plugin", "demo-fetcher", "演示", "latest",
        "--summary", "x", "--out", str(tmp_path / "x"),
    ])
    assert code == 2


@pytest.mark.parametrize(
    ("kind", "package_id"), [("plugin", "demo-source"), ("template", "social/market/demo")]
)
def test_defaults_are_unsigned_drafts_with_readable_market_metadata(
    kind: str, package_id: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(new_submission, "REGISTRY", tmp_path)
    # 引号和反斜杠是展示文本，即使在 Python 的模块开头也不改变源码语法。
    name = '演示 """ 引号'
    summary = '逐行读取 "A\\B"'
    assert new_submission.main([kind, package_id, name, "1.0.0", "--summary", summary]) == 0
    assert "未签名、未投稿" in capsys.readouterr().out
    out = tmp_path / "market-drafts" / f"{kind}s" / package_id
    assert not (tmp_path / "submissions").exists()
    assert not (out / "package.manifest.json").exists()
    assert not (out / "submission.json").exists()
    # 仅调用维护工具的只读投影，不生成签名、不发布；作者不用另填一次摘要。
    metadata, _ = read_market_metadata(out, {"package_type": kind, "package_id": package_id}, {})
    assert (metadata["name"], metadata["summary"], metadata["compatible_core"], metadata["license"]) == (
        name, summary, ">=0.11.2", "MIT",
    )
    readme = (out / "README.md").read_text(encoding="utf-8")
    assert f'check_draft.py "market-drafts/{kind}s/{package_id}"' in readme
    assert f'--submission "submissions/{kind}s/{{创作者指纹}}/{package_id}"' in readme
    if kind == "template":
        document = yaml.safe_load((out / "template.yaml").read_text(encoding="utf-8"))
        assert document["template_version"] == 1
        assert document["source"] == {"kind": "static_html", "seeds": []}
    else:
        tree = ast.parse((out / "plugin.py").read_text(encoding="utf-8"))
        handle, = [
            node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "handle"
        ]
        assert [arg.arg for arg in handle.args.args] == ["operation", "payload"]


@pytest.mark.parametrize(
    ("old", "new", "error"),
    [("def handle(", "def run(", "handle"), ("source.seed", "other.check", "门 4")],
)
def test_plugin_draft_self_check_rejects_broken_host_entry(
    tmp_path: Path, old: str, new: str, error: str,
) -> None:
    out = tmp_path / "draft"
    assert new_submission.main([
        "plugin", "demo-source", "示例", "1.0.0", "--summary", "测试", "--out", str(out),
    ]) == 0
    source = out / "plugin.py"
    source.write_text(source.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    with pytest.raises(ValueError, match=error):
        check_draft.check_draft(out)


def test_self_check_plugin_rejects_name_mismatch(tmp_path: Path) -> None:
    out = tmp_path / "p"
    out.mkdir()
    yaml_meta = {"name": "B", "version": "1.0.0", "license": "MIT",
                 "compatible_core": ">=0.11.2"}
    (out / "plugin.py").write_text(
        "PLUGIN_METADATA = {'name': 'A', 'version': '1.0.0', 'license': 'MIT',\n"
        " 'plugin_types': ['source'], 'permissions': [], 'domains': [],\n"
        " 'input_files': [], 'dependencies': [], 'required_capabilities': {},\n"
        " 'execution_mode': 'subprocess', 'compatible_core': '>=0.11.2'}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="name"):
        check_draft._self_check_plugin(out, "demo", yaml_meta)


def test_self_check_template_rejects_missing_required_field(tmp_path: Path) -> None:
    block = {"id": "social/market/x", "name": "x", "version": "1.0.0",
             "category": "general", "compatible_core": ">=0.11.2"}
    with pytest.raises(ValueError, match="license"):
        check_draft._self_check_template(tmp_path, "social/market/x", block)


@pytest.mark.parametrize(("yaml_id", "runtime_name", "override", "expected"), [
    ("demo-source", "demo-source", "", "用户看见的名称"),
    ("demo-source", "demo-source", "人工审核名称", "人工审核名称"),
    ("other-source", "demo-source", "", "demo-source"),
    ("demo-source", "旧版运行时名称", "", "旧版运行时名称"),
])
def test_projected_label_never_overrides_identity(yaml_id, runtime_name, override, expected, monkeypatch, tmp_path):
    import finalize_submission

    declaration = {key: [] for key in ("permissions", "input_files", "domains", "dependencies")}
    declaration["required_capabilities"] = {}
    monkeypatch.setattr(finalize_submission, "read_plugin_contract", lambda _source: (
        {"name": runtime_name}, {"id": yaml_id, "name": "用户看见的名称"}, declaration,
    ))
    manifest = {"package_type": "plugin", "package_id": "demo-source"}
    overlay = {"market_metadata": {"name": override}}
    metadata, original = read_market_metadata(tmp_path, manifest, overlay)
    assert metadata["name"] == expected and original is declaration
    assert manifest["package_id"] == "demo-source"
