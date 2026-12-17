"""The market release preflight must cover each explicitly advertised Python ABI."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections.abc import Callable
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
    adjust: Callable[[dict], None] | None = None,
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
    if adjust is not None:
        adjust(recipe)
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


def _cross_platform_direct(
    recipe: dict, *, include_windows: bool, requires: object,
    windows_format: str = "whl",
) -> None:
    recipe["platforms"] = ["windows", "linux"]
    if requires is not None:
        recipe["requires"] = requires
    artifacts = recipe["artifacts"]
    artifacts[0]["platforms"] = ["windows"]
    artifacts.append({
        **artifacts[0], "platforms": ["linux"],
        "url": "https://example.invalid/wheels/owned_processor-1.0-cp313-abi3-manylinux_2_17_x86_64.whl",
    })
    artifacts[0]["format"] = windows_format
    recipe["platform_matrix"] = {
        "windows": {"x86_64": {"artifacts": [0, 1] if include_windows else [1]}},
        "linux": {"x86_64": {"artifacts": [1, 2]}},
    }


def test_direct_dependency_cannot_disappear_from_one_explicit_cell(tmp_path: Path) -> None:
    def run(name: str, *, include_windows: bool, requires: object, windows_format: str = "whl"):
        return _run(
            tmp_path / name, "cp313-abi3", top_abi="cp313",
            adjust=lambda recipe: _cross_platform_direct(
                recipe, include_windows=include_windows, requires=requires, windows_format=windows_format,
            ),
        )

    missing = run("missing", include_windows=False, requires=["Owned.Processor"])
    assert missing.returncode == 1 and not missing.stdout, (missing.stdout, missing.stderr)
    assert "windows/x86_64/cp313: 缺少直接依赖的固定 wheel owned-processor" in missing.stderr
    assert "linux/x86_64/cp313" not in missing.stderr

    for name, include_windows, requires in (
        ("list", True, ["Owned.Processor"]),
        ("mapping", True, {"owned_processor": ">=1,<2"}),
        ("string", True, "OWNED-PROCESSOR"),
        ("legacy-no-direct", False, None),
    ):
        fixed = run(name, include_windows=include_windows, requires=requires)
        assert fixed.returncode == 0 and not fixed.stderr, (fixed.stdout, fixed.stderr)

    raw = run("raw", include_windows=True, requires=["owned-processor"], windows_format="raw")
    assert raw.returncode == 1 and "windows/x86_64/cp313" in raw.stderr


def test_direct_dependency_gate_does_not_interpret_environment_markers(tmp_path: Path) -> None:
    marked = _run(tmp_path / "marked", "cp313-abi3", top_abi="cp313", adjust=lambda recipe: recipe.update({
        "requires": {"owned-processor": ">=1; sys_platform == 'linux'"},
    }))
    assert marked.returncode == 1 and not marked.stdout
    assert "requires 版本约束不支持环境标记" in marked.stderr



def test_non_wheel_recipe_preserves_its_own_validation(tmp_path: Path) -> None:
    def adjust(recipe: dict) -> None:
        recipe["kind"] = "data"
        recipe["requires"] = ["owned-processor"]
        recipe["artifacts"] = [{
            "url": "https://example.invalid/assets/owned-data.zip", "sha256": "b" * 64, "size": 100,
        }]

    valid = _run(tmp_path / "data", "cp313-abi3", adjust=adjust)
    assert valid.returncode == 0 and not valid.stderr, (valid.stdout, valid.stderr)



def _run_linux_direct_tag(
    tmp_path: Path, python_abi_and_platform: str, *, direct: bool = True, target_abi: str = "cp313",
):
    def adjust(recipe: dict) -> None:
        _cross_platform_direct(recipe, include_windows=True, requires=["owned-processor"] if direct else None)
        name = "owned_processor-1.0-" + python_abi_and_platform + ".whl"
        recipe["artifacts"][2]["url"] = "https://example.invalid/wheels/" + name

    return _run(
        tmp_path, "cp313-abi3" if target_abi == "cp313" else "py3-none",
        top_abi=target_abi, adjust=adjust,
    )


def test_direct_dependency_rejects_unrecognized_native_architecture(tmp_path: Path) -> None:
    tag = "cp313-abi3-manylinux_2_17_ppc64le"
    bad = _run_linux_direct_tag(tmp_path / "unsupported-arch", tag)
    assert bad.returncode == 1 and not bad.stdout, (bad.stdout, bad.stderr)
    assert "linux/x86_64/cp313: 缺少直接依赖的固定 wheel owned-processor" in bad.stderr
    assert "windows/x86_64/cp313" not in bad.stderr

    legacy = _run_linux_direct_tag(tmp_path / "legacy-unpinned", tag, direct=False)
    assert legacy.returncode == 0 and not legacy.stderr, (legacy.stdout, legacy.stderr)


@pytest.mark.parametrize(("tag", "allowed"), [
    ("cp313-abi3-manylinux_2_17_x86_64.manylinux2014_x86_64", True),
    ("py3-none-any", True),
    ("cp313-abi3-any", False),
    ("cp313-abi3-manylinux_2_17_aarch64", False),
    ("cp313-abi3-macosx_11_0_x86_64", False),
    ("cp313-abi3-manylinux_2_17_x86%5f64", False),
])
def test_direct_dependency_platform_and_universal_tags(tmp_path: Path, tag: str, allowed: bool) -> None:
    outcome = _run_linux_direct_tag(tmp_path / "tag", tag)
    if allowed:
        assert outcome.returncode == 0 and not outcome.stderr, (outcome.stdout, outcome.stderr)
    else:
        assert outcome.returncode == 1 and not outcome.stdout, (outcome.stdout, outcome.stderr)
        assert "linux/x86_64/cp313" in outcome.stderr



def test_direct_pin_does_not_infer_another_interpreter_from_permissive_legacy_abi(tmp_path: Path) -> None:
    unknown = _run_linux_direct_tag(tmp_path / "non-cpython", "py3-none-any", target_abi="pp313")
    assert unknown.returncode == 1 and not unknown.stdout, (unknown.stdout, unknown.stderr)
    assert "linux/x86_64/pp313: 缺少直接依赖的固定 wheel owned-processor" in unknown.stderr



def test_compound_direct_pin_cannot_claim_another_platform(tmp_path: Path) -> None:
    def adjust(recipe: dict) -> None:
        _cross_platform_direct(recipe, include_windows=True, requires=["owned-processor"])
        recipe["artifacts"][0]["url"] = (
            "https://example.invalid/wheels/owned_processor-1.0-cp313-abi3-"
            "manylinux_2_17_x86_64.win_amd64.whl"
        )

    windows = _run(tmp_path / "windows-mixed", "cp313-abi3", top_abi="cp313", adjust=adjust)
    assert windows.returncode == 1 and not windows.stdout, (windows.stdout, windows.stderr)
    assert "windows/x86_64/cp313: 缺少直接依赖的固定 wheel owned-processor" in windows.stderr
    assert "linux/x86_64/cp313" not in windows.stderr


def _run_macos_direct_tag(tmp_path: Path, tag: str):
    def adjust(recipe: dict) -> None:
        recipe.update(
            requires=["owned-processor"], platforms=["windows", "macos"],
            architectures=["x86_64", "aarch64"],
            platform_matrix={
                "windows": {"x86_64": {"artifacts": [0, 1]}},
                "macos": {"x86_64": {"artifacts": [1, 2]}, "aarch64": {"artifacts": [1, 2]}},
            },
        )
        artifacts = recipe["artifacts"]
        artifacts[0]["platforms"] = ["windows"]
        artifacts.append({
            **artifacts[0], "platforms": ["macos"],
            "url": f"https://example.invalid/wheels/owned_processor-1.0-cp313-abi3-{tag}.whl",
        })

    return _run(tmp_path, "cp313-abi3", top_abi="cp313", adjust=adjust)


def test_compound_direct_pin_cannot_mix_macos_architectures(tmp_path: Path) -> None:
    mixed = _run_macos_direct_tag(
        tmp_path / "macos-mixed", "macosx_10_9_x86_64.macosx_11_0_arm64",
    )
    assert mixed.returncode == 1 and not mixed.stdout, (mixed.stdout, mixed.stderr)
    assert "macos/x86_64/cp313: 缺少直接依赖的固定 wheel owned-processor" in mixed.stderr

    universal = _run_macos_direct_tag(tmp_path / "macos-universal", "macosx_11_0_universal2")
    assert universal.returncode == 0 and not universal.stderr, (universal.stdout, universal.stderr)


def test_host_architecture_hint_can_only_veto_a_direct_pin(tmp_path: Path) -> None:
    def adjust(recipe: dict) -> None:
        _cross_platform_direct(recipe, include_windows=True, requires=["owned-processor"])
        recipe["artifacts"][2]["url"] += "?build=arm64"

    dropped_by_host = _run(tmp_path / "wrong-host-hint", "cp313-abi3", top_abi="cp313", adjust=adjust)
    assert dropped_by_host.returncode == 1 and not dropped_by_host.stdout
    assert "linux/x86_64/cp313: 缺少直接依赖的固定 wheel owned-processor" in dropped_by_host.stderr



def _direct_release_fixture(
    tmp_path: Path, *, alternative: str = "2.0", suffix: str = "py3-none-any",
    digest: str = "b" * 64, target: str = "site-packages",
    declared_abi: list[str] | None = None, explicit: bool = True, infer_abi: bool = False,
    projection: dict | None = None, only_alternative: bool = False,
):
    abis = ["cp313"] if declared_abi is None else declared_abi
    base_tag = f"{abis[0]}-{abis[0]}"

    def adjust(recipe: dict) -> None:
        if explicit:
            recipe["requires"] = ["owned-processor"]
        artifacts = recipe["artifacts"]
        artifacts[0]["extract_to"] = "site-packages/"
        artifacts.append({
            **artifacts[0], "extract_to": target, "sha256": digest,
            "url": f"https://example.invalid/wheels/owned_processor-{alternative}-{suffix}.whl",
            **(projection or {}),
        })
        if only_alternative:
            artifacts.pop(0)

    return _run(tmp_path, base_tag, top_abi=abis, declared=not infer_abi, adjust=adjust)


def test_direct_release_conflict_rejects_two_different_pins_in_one_selected_target(tmp_path: Path) -> None:
    conflict = _direct_release_fixture(tmp_path / "same-target", target="SITE-PACKAGES")
    assert conflict.returncode == 1 and not conflict.stdout, (conflict.stdout, conflict.stderr)
    assert ("windows/x86_64/cp313: 直接依赖 owned-processor 在 site-packages "
            "有不同版本和不同 SHA256 的固定 wheel: 1, 2") in conflict.stderr


def test_direct_release_keeps_same_version_fallback_and_identical_bytes(tmp_path: Path) -> None:
    scenarios = (
        ("generic-native-same-release", {"alternative": "1.0"}),
        ("equivalent-decimal-release", {"alternative": "v01.0.0"}),
        ("same-byte-mirror", {"digest": "a" * 64}),
        ("unsupported-version-not-resolved", {"alternative": "2.0rc1"}),
    )
    for label, options in scenarios:
        accepted = _direct_release_fixture(tmp_path / label, **options)
        assert accepted.returncode == 0 and not accepted.stderr, (accepted.stdout, accepted.stderr)


def test_direct_release_keeps_distinct_targets_abis_and_legacy_choices(tmp_path: Path) -> None:
    scenarios = (
        ("separate-target", {"target": "other-packages"}),
        ("separate-abi", {"declared_abi": ["cp312", "cp313"], "suffix": "cp313-cp313-win_amd64"}),
        ("no-explicit-abi", {"infer_abi": True, "suffix": "cp312-cp312-win_amd64"}),
        ("legacy-without-requires", {"explicit": False}),
    )
    for label, options in scenarios:
        accepted = _direct_release_fixture(tmp_path / label, **options)
        assert accepted.returncode == 0 and not accepted.stderr, (accepted.stdout, accepted.stderr)



def test_direct_release_filtered_or_stripped_wheel_is_not_an_overlap_witness(tmp_path: Path) -> None:
    for label, projection in (
        ("unrelated-member", {"include": ["some_other_path.txt"]}),
        ("empty-include", {"include": []}),
        ("strip-components", {"strip_components": 1}),
    ):
        accepted = _direct_release_fixture(tmp_path / label, projection=projection)
        assert accepted.returncode == 0 and not accepted.stderr, (accepted.stdout, accepted.stderr)

    full = _direct_release_fixture(tmp_path / "explicit-unfiltered", projection={
        "include": None, "strip_components": 0,
    })
    assert full.returncode == 1 and "有不同版本和不同 SHA256" in full.stderr

    projected_only = _direct_release_fixture(
        tmp_path / "legacy-availability", projection={"include": ["some_other_path.txt"]}, only_alternative=True,
    )
    assert projected_only.returncode == 0 and not projected_only.stderr, (projected_only.stdout, projected_only.stderr)



def test_direct_wheel_pin_with_explicit_empty_include_supplies_no_members(tmp_path: Path) -> None:
    absent = _direct_release_fixture(
        tmp_path / "empty-only", projection={"include": []}, only_alternative=True,
    )
    assert absent.returncode == 1 and not absent.stdout, (absent.stdout, absent.stderr)
    assert "windows/x86_64/cp313: 缺少直接依赖的固定 wheel owned-processor" in absent.stderr

    scenarios = (
        ("unrestricted", {"projection": {"include": None}, "only_alternative": True}),
        ("nonempty-projection", {"projection": {"include": ["some_module.py"]}, "only_alternative": True}),
        ("stripped-wheel", {"projection": {"strip_components": 1}, "only_alternative": True}),
        ("unrelated-empty-alternative", {"projection": {"include": []}}),
        ("legacy-no-direct", {"projection": {"include": []}, "only_alternative": True, "explicit": False}),
    )
    for name, options in scenarios:
        accepted = _direct_release_fixture(tmp_path / name, **options)
        assert accepted.returncode == 0 and not accepted.stderr, (accepted.stdout, accepted.stderr)
