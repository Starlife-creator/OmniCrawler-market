"""Check component revisions before and after market publication.

These candidates refine documentation/capabilities, not upstream dependencies.
Check both that the package closure is unchanged and that the *new* lock digest
captures the candidate recipe. Don't execute code from the candidate source.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from check_component_recipes import check_recipe, load_recipe
from component_examples import EXAMPLES

ROOT = Path(__file__).resolve().parents[2]
CANDIDATES = ROOT / "candidates/components"
OCR = {"ocr-doctr", "ocr-easyocr", "ocr-paddle", "ocr-rapidocr"}
MATRIX_REVISIONS = {"ocr-rapidocr", "rapidfuzz", "deepdiff", "export-docx", "dedup-simhash", "parse-datetime"}
COMPONENTS = sorted(set(EXAMPLES) | OCR | MATRIX_REVISIONS)


@pytest.mark.parametrize("cid", COMPONENTS)
def test_offline_candidate_is_complete_and_does_not_swap_artifacts(cid: str, tmp_path: Path) -> None:
    recipes = list((CANDIDATES / cid).glob("*/recipe.json"))
    assert recipes, f"expected a source revision for {cid}"
    path = max(recipes, key=lambda p: tuple(map(int, p.parent.name.split("."))))
    live_path, = (ROOT / "components").glob(f"*/{cid}/recipe.json")
    candidate = load_recipe(path)
    live = load_recipe(live_path)
    assert candidate["id"] == live["id"] == cid
    assert candidate["version"] == path.parent.name
    candidate_version = tuple(map(int, candidate["version"].split(".")))
    live_version = tuple(map(int, live["version"].split(".")))
    assert candidate_version >= live_version
    assert {p.name for p in path.parent.iterdir()} == {"recipe.json", "deps.lock.json", "listing.md"}
    if candidate_version == live_version:
        for filename in ("recipe.json", "deps.lock.json", "listing.md"):
            assert (path.parent / filename).read_bytes() == (live_path.parent / filename).read_bytes()
    allowed = {"description", "version"}
    if cid in MATRIX_REVISIONS:
        allowed.add("platform_architectures")
        assert candidate["platform_architectures"] == {
            platform: ["x86_64"] if platform == "windows" else ["x86_64", "aarch64"]
            for platform in candidate["platforms"]
        }
    assert set(candidate) - allowed == set(live) - allowed
    if cid == "dedup-simhash":
        allowed.add("provides")
        assert candidate["provides"] == ["dedupe.minhash"]
    assert all(candidate[key] == live[key] for key in live.keys() - allowed)
    live_lock = json.loads(live_path.with_name("deps.lock.json").read_text(encoding="utf-8"))
    new_lock = json.loads(path.with_name("deps.lock.json").read_text(encoding="utf-8"))
    assert new_lock["packages"] == live_lock["packages"]
    # Validate in normal recipe layout; OCR rules use the actual component ID as the basename.
    normal = tmp_path / cid
    shutil.copytree(path.parent, normal)
    assert check_recipe(normal / "recipe.json") == []
