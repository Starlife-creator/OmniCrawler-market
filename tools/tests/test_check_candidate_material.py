from pathlib import Path

from check_candidate_material import check


def test_valid_sources_are_read_not_executed(tmp_path: Path) -> None:
    (tmp_path / "plugin.py").write_text("raise RuntimeError('not executed')\n", encoding="utf-8")
    (tmp_path / "template.yaml").write_text("a: 1\n", encoding="utf-8")
    (tmp_path / "recipe.json").write_text('{"a": 1}', encoding="utf-8")
    assert not check(tmp_path)


def test_invalid_sources_and_signatures_reported(tmp_path: Path) -> None:
    (tmp_path / "bad.py").write_text("def (", encoding="utf-8")
    (tmp_path / "broken.json").write_text("{", encoding="utf-8")
    (tmp_path / "plugin.py.sig").write_bytes(b"fixture")
    assert [issue.split(":")[0] for issue in check(tmp_path)] == [
        "bad.py", "broken.json", "plugin.py.sig",
    ]
