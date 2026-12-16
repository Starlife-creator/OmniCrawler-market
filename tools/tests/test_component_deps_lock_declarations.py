"""Offline author checks for the market dependency closure; no wheel execution."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1]
_OFFLINE = """
import runpy, sys
def audit(event, args):
    if event in {"socket.connect", "socket.bind", "socket.getaddrinfo"}:
        raise AssertionError("the market dependency check attempted to use the network")
sys.addaudithook(audit)
script = sys.argv[1]
sys.argv = sys.argv[1:]
sys.path.insert(0, str(__import__("pathlib").Path(script).resolve().parent))
runpy.run_path(script, run_name="__main__")
"""


def _wheel(filename: str, digest: str, mirror: str) -> dict[str, object]:
    return {
        "url": f"https://{mirror}.example.invalid/output/{filename}",
        "sha256": digest * 64,
        "size": 101,
        "format": "whl",
    }


def _fixture(
    path: Path,
    artifacts: list[dict[str, object]],
    packages: list[str],
    *,
    requires: object = None,
) -> Path:
    recipe = {
        "name": "self-owned fixture", "version": "1.0.0", "kind": "wheel-pack",
        "platforms": ["windows", "linux"], "architectures": ["x86_64"],
        "artifacts": artifacts, "entry": {}, "provides": ["text.demo"],
    }
    if requires is not None:
        recipe["requires"] = requires
    canonical = json.dumps(recipe, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    path.mkdir()
    (path / "recipe.json").write_bytes(canonical)
    (path / "deps.lock.json").write_text(json.dumps({
        "recipe_digest": hashlib.sha256(canonical).hexdigest(), "python_version": "3.13",
        "packages": packages,
    }), encoding="utf-8")
    return path


def _run(path: Path) -> subprocess.CompletedProcess[str]:
    baseline = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in path.iterdir()}
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", "-c", _OFFLINE,
         str(TOOLS / "component_deps_lock.py"), "--recipe", str(path / "recipe.json"), "--check"],
        cwd=path, capture_output=True, encoding="utf-8", timeout=15, check=False,
    )
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in path.iterdir()} == baseline
    return result


@pytest.mark.parametrize("requires", ["Required.Tool", ["required-tool"], {"required_tool": ">=1,<2"}])
def test_lock_must_include_each_host_required_declaration(tmp_path: Path, requires: object) -> None:
    artifacts = [_wheel("foundation-1.0-py3-none-any.whl", "a", "one"),
                 _wheel("required_tool-1.1-py3-none-any.whl", "b", "one")]
    omitted = _fixture(tmp_path / "omitted", artifacts, ["foundation"], requires=requires)
    red = _run(omitted)
    assert red.returncode == 1 and "requires" in red.stderr and "required-tool" in red.stderr and not red.stdout
    matched = _fixture(tmp_path / "matched", artifacts, ["foundation", "REQUIRED.Tool"], requires=requires)
    green = _run(matched)
    assert green.returncode == 0 and "2 个包" in green.stdout, (green.stdout, green.stderr)


def test_different_digest_for_same_wheel_basename_not_equivalent_mirrors(tmp_path: Path) -> None:
    first = _wheel("data_table-2.0%2Bvendor-py3-none-any.whl?download=1", "a", "one")
    second = _wheel("data_table-2.0+vendor-py3-none-any.whl#mirror", "b", "two")
    conflict = _run(_fixture(tmp_path / "conflict", [first, second], ["data-table"]))
    assert conflict.returncode == 1 and "同名" in conflict.stderr and "sha256" in conflict.stderr and not conflict.stdout
    same = dict(second, sha256=str(first["sha256"]).upper())
    green = _run(_fixture(tmp_path / "same-mirror", [first, same], ["data-table"]))
    assert green.returncode == 0 and "1 个包" in green.stdout, (green.stdout, green.stderr)
    alternate = _wheel("data_table-2.0+vendor-cp313-cp313-win_amd64.whl", "c", "two")
    green = _run(_fixture(tmp_path / "other-build", [first, alternate], ["data-table"]))
    assert green.returncode == 0, (green.stdout, green.stderr)


def test_absent_upstream_extra_does_not_become_required(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(TOOLS))
    from component_deps_lock import _dep_names

    requires = _dep_names(["Local.Table (>=1)", "optional-cache>=2; extra == 'speed'"])
    assert requires == ["Local.Table"]
    path = _fixture(tmp_path / "base-only", [_wheel("local_table-1.0-py3-none-any.whl", "e", "one")],
                    ["local-table"], requires=requires)
    result = _run(path)
    assert result.returncode == 0 and not result.stderr, (result.stdout, result.stderr)


def test_non_text_digest_is_not_an_artifact_identity(tmp_path: Path) -> None:
    number = int("1" * 64)
    bad = dict(_wheel("demo-1.0-py3-none-any.whl", "1", "one"), sha256=number)
    red = _run(_fixture(tmp_path / "not-a-hash-string", [bad], ["demo"]))
    assert red.returncode == 1 and "sha256" in red.stderr and not red.stdout and "Traceback" not in red.stderr
