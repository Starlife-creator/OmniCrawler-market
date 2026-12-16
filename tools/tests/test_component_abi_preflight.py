"""The market release preflight must cover each explicitly advertised Python ABI."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

CHECKER = Path(__file__).resolve().parents[1] / "check_component_recipes.py"
_OFFLINE = """
import runpy,sys
def veto(event,args):
    if event.startswith("socket.") or event == "subprocess.Popen":
        raise AssertionError("static recipe preflight must not use network or spawn a child")
sys.addaudithook(veto)
sys.argv=sys.argv[1:]
runpy.run_path(sys.argv[0],run_name="__main__")
"""


def _run(
    path: Path, binary_tag: str, *, precise: bool = False, declared: bool = True,
    top_abi: str | list[str] | None = None, cell_abi: tuple[str, ...] | None = ("cp313",),
):
    names = [f"owned_processor-1.0-{binary_tag}-win_amd64.whl", "owned_helpers-1.0-py3-none-any.whl"]
    recipe = {
        "name": "Owned preflight scenario", "version": "1.0.0", "kind": "wheel-pack",
        "platforms": ["windows"], "architectures": ["x86_64"], "entry": {},
        "provides": ["text.demo"],
        "artifacts": [{"url": f"https://example.invalid/wheels/{n}", "sha256": "a"*64, "size": 100}
                      for n in names],
    }
    if declared:
        recipe["python_abi"] = ["cp312", "cp313"] if top_abi is None else top_abi
    if precise:
        detail = {"artifacts": [0, 1]}
        if cell_abi is not None:
            detail["abi"] = list(cell_abi)
        recipe["platform_matrix"] = {"windows": {"x86_64": detail}}
    path.mkdir()
    raw=json.dumps(recipe, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    (path/"recipe.json").write_bytes(raw)
    (path/"deps.lock.json").write_text(json.dumps({
        "recipe_digest": hashlib.sha256(raw).hexdigest(),
        "packages": ["owned-processor","owned-helpers"],
    }), encoding="utf-8")
    before={v.name:(v.read_bytes(),v.stat().st_mtime_ns) for v in path.iterdir()}
    result=subprocess.run(
        [sys.executable,"-I","-B","-X","utf8","-c",_OFFLINE,str(CHECKER),"--root",str(path)],
        cwd=path, capture_output=True, encoding="utf-8", timeout=15, check=False,
    )
    assert before=={v.name:(v.read_bytes(),v.stat().st_mtime_ns) for v in path.iterdir()}
    return result


@pytest.mark.parametrize("binary_tag", ["cp313-cp313", "cp313-abi3"])
def test_gate_does_not_infer_older_native_abi_from_another_explicit_cell(tmp_path: Path, binary_tag: str) -> None:
    result=_run(tmp_path/"incomplete",binary_tag)
    assert result.returncode==1 and not result.stdout and "windows/x86_64/cp312" in result.stderr
    assert "owned-processor" in result.stderr and "owned-helpers" not in result.stderr


def test_compatible_abi3_precise_cell_and_abi_unspecified_stay_accepted(tmp_path: Path) -> None:
    for path,native_tag,precise,declared in (
        ("stable-abi", "cp312-abi3", False, True),
        ("precise-cell", "cp313-cp313", True, True),
        ("historical-no-abi", "cp313-cp313", False, False),
    ):
        result=_run(tmp_path/path,native_tag,precise=precise,declared=declared)
        assert result.returncode==0 and not result.stderr, (result.stdout,result.stderr)


def test_disjoint_global_and_cell_abi_constraints_cannot_claim_any_support(tmp_path: Path) -> None:
    result = _run(tmp_path / "disjoint", "cp313-abi3", precise=True,
                  top_abi=["cp312"], cell_abi=("cp313",))
    assert result.returncode == 1 and not result.stdout
    assert "windows/x86_64" in result.stderr and "python_abi" in result.stderr
    assert "platform_matrix.abi" in result.stderr


def test_cell_checks_only_the_abis_allowed_by_both_declarations(tmp_path: Path) -> None:
    result = _run(tmp_path / "overlap", "cp313-cp313", precise=True,
                  top_abi=["cp312", "cp313"], cell_abi=("cp313", "cp314"))
    assert result.returncode == 0 and not result.stderr, (result.stdout, result.stderr)
    result = _run(tmp_path / "common-but-unsupplied", "cp313-abi3", precise=True,
                  top_abi=["cp312", "cp313"], cell_abi=("cp311", "cp312"))
    assert result.returncode == 1 and "windows/x86_64/cp312" in result.stderr
    assert "windows/x86_64/cp311" not in result.stderr


def test_cell_only_and_global_string_are_both_supported_contracts(tmp_path: Path) -> None:
    cell = _run(tmp_path / "cell-only", "cp313-cp313", precise=True, declared=False)
    assert cell.returncode == 0 and not cell.stderr, (cell.stdout, cell.stderr)
    global_only = _run(tmp_path / "global-only", "cp313-cp313", precise=True,
                       top_abi="cp313", cell_abi=None)
    assert global_only.returncode == 0 and not global_only.stderr, (global_only.stdout, global_only.stderr)
