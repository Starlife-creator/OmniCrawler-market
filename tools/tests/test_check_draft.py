"""Exercise the author's edit/check/fix loop using only locally generated unsigned files."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import check_draft
import new_submission
import pytest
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
