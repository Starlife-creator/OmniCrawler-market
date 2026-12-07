"""Exact author checks must not silently validate zero submissions or a different package."""
from __future__ import annotations

from pathlib import Path

import pytest
import validate_submission as validator


@pytest.mark.parametrize("absolute", [False, True])
def test_exact_routes_only_selected_directory_to_the_batch_validator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], absolute: bool,
) -> None:
    registry = tmp_path / "market"
    relative = Path("submissions/templates/creator/social/market/my-template")
    selected = registry / relative
    selected.mkdir(parents=True)
    (selected / validator.MANIFEST).write_text('{"files": {"listing.md": "hash"}}', encoding="utf-8")
    unrelated = registry / "submissions/plugins/other/unrelated"
    unrelated.mkdir(parents=True)
    (unrelated / "submission.json").write_text("{}", encoding="utf-8")
    calls = []

    def record(root: Path, submissions: Path) -> tuple[str, str]:
        calls.append((root, submissions))
        return "template", "social/market/my-template"

    # 只替换既有验证器以观测路由，不构造密钥；下方缺件负样例运行真实验证器。
    monkeypatch.setattr(validator, "validate_one", record)
    monkeypatch.chdir(tmp_path)
    target = str(selected if absolute else relative)
    assert validator.main(["--registry", str(registry), "--submission", target]) == 0
    assert calls == [(selected, registry / "submissions")]
    output = capsys.readouterr().out
    assert "templates/creator/social/market/my-template" in output
    assert "unrelated" not in output


@pytest.mark.parametrize(
    ("target", "make_directory", "error"),
    [
        ("submissions/plugins/creator/no-such-package", False, "不存在"),
        ("submissions/plugins/creator/unsigned-draft", True, "缺少 package.manifest.json"),
        ("submissions/plugins/creator", True, "请指定"),
        ("submissions/components/creator/recipe", True, "请指定"),
        ("market-drafts/plugins/demo", True, "必须位于"),
    ],
)
def test_exact_never_reports_success_for_missing_or_wrong_target(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], target: str, make_directory: bool, error: str,
) -> None:
    if make_directory:
        (tmp_path / target).mkdir(parents=True)
    assert validator.main(["--registry", str(tmp_path), "--submission", target]) == 1
    output = capsys.readouterr().out
    assert error in output
    assert "OK" not in output


def test_implicit_empty_batch_remains_a_noop(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert validator.main(["--registry", str(tmp_path)]) == 0
    assert "暂无投稿" in capsys.readouterr().out


def test_selected_partial_submission_is_not_skipped(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "submissions/plugins/creator/partial"
    target.mkdir(parents=True)
    # 无需真实签名：缺 submission.json 应在读任何载荷之前返回清楚的错误。
    for name in (validator.MANIFEST, validator.CREATOR_SIG, "creator.identity"):
        (target / name).touch()
    assert validator.main(["--registry", str(tmp_path), "--submission", str(target)]) == 1
    assert "缺少 submission.json" in capsys.readouterr().out


def test_invalid_dependency_shape_reports_the_validator_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="dependencies 必须是列表"):
        validator.gate3_dependencies_consistency(tmp_path, {"dependencies": "not a list"}, "")
