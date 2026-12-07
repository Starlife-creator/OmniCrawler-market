"""An unsigned data recipe must satisfy both shared and kind-specific author checks."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

CHECKER = Path(__file__).resolve().parents[1] / "check_component_recipes.py"


@pytest.fixture
def data_recipe(tmp_path: Path) -> Path:
    directory = tmp_path / "demo-lexicon"
    directory.mkdir()
    data = b"example dictionary\n"
    recipe = {
        "name": "Demo lexicon", "version": "1.0.0", "kind": "data",
        "platforms": ["linux", "windows"], "architectures": ["x86_64"],
        "provides": ["text.lexicon"], "entry": {},
        "artifacts": [{
            "url": "https://example.invalid/dictionary.txt",
            "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
        }],
    }
    path = directory / "recipe.json"
    path.write_text(json.dumps(recipe), encoding="utf-8")
    return path


def check(path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(CHECKER), "--root", str(path.parent)],
        cwd=path.parent, capture_output=True, encoding="utf-8", timeout=15, check=False,
    )


def test_author_can_fix_missing_capability_without_wheel_or_lock(data_recipe: Path) -> None:
    original = data_recipe.read_bytes()
    recipe = json.loads(original)
    del recipe["provides"]
    data_recipe.write_text(json.dumps(recipe), encoding="utf-8")

    result = check(data_recipe)
    assert result.returncode == 1
    assert "demo-lexicon: 没有声明 provides" in result.stderr
    assert not result.stdout

    data_recipe.write_bytes(original)
    result = check(data_recipe)
    assert result.returncode == 0, result.stderr
    assert "1 份配方全部通过" in result.stdout
    assert list(data_recipe.parent.iterdir()) == [data_recipe]
    assert data_recipe.read_bytes() == original


def test_data_diagnostics_include_every_applicable_rule(data_recipe: Path) -> None:
    recipe = json.loads(data_recipe.read_bytes())
    recipe["provides"].append("text.lexicon")
    del recipe["artifacts"][0]["size"]
    data_recipe.write_text(json.dumps(recipe), encoding="utf-8")
    # Only a synthetic file inventory: no keys, signatures or published bytes.
    (data_recipe.parent / "package.manifest.json").write_text(
        json.dumps({"files": {"listing.md": "sha256:" + "a" * 64}}), encoding="utf-8",
    )
    result = check(data_recipe)
    assert result.returncode == 1
    assert "provides 含重复项" in result.stderr
    assert "清单记录了不存在的文件 listing.md" in result.stderr
    assert "dictionary.txt 没声明 size" in result.stderr
    assert "deps.lock.json" not in result.stderr
