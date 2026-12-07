"""Check a wheel-pack author's offline edit/check loop without downloading artifacts."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1]


def _write(root: Path, urls: Iterable[str | dict[str, str]], packages: object) -> tuple[Path, Path]:
    recipe = {
        "kind": "wheel-pack", "name": "demo", "version": "1.0.0",
        "platforms": ["linux"], "architectures": ["x86_64"], "entry": {},
        "provides": ["text.demo"], "artifacts": [
            {"sha256": "0" * 64, "size": 1, **({"url": url} if isinstance(url, str) else url)}
            for url in urls
        ],
    }
    raw = json.dumps(recipe, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    path = root / "recipe.json"
    path.write_bytes(raw)
    lock = root / "deps.lock.json"
    lock.write_text(json.dumps({
        "recipe_digest": hashlib.sha256(raw).hexdigest(), "packages": packages,
    }), encoding="utf-8")
    return path, lock


def _run(command: str, path: Path) -> subprocess.CompletedProcess[str]:
    args = ["--root", str(path.parent)] if command == "check_component_recipes.py" else [
        "--recipe", str(path), "--check",
    ]
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in path.parent.iterdir()}
    result = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(TOOLS / command), *args],
        cwd=path.parent, capture_output=True, encoding="utf-8", timeout=15, check=False,
    )
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in path.parent.iterdir()} == before
    return result


@pytest.mark.parametrize("command", ["check_component_recipes.py", "component_deps_lock.py"])
def test_similarly_named_wheel_does_not_cover_the_missing_project(tmp_path: Path, command: str) -> None:
    stem = "https://example.invalid/wheels/"
    extra = stem + "demo_widget_extra-1.0-py3-none-any.whl"
    required = ["demo-widget", "Demo.Widget.Extra"]
    path, _ = _write(tmp_path, [extra], required)
    result = _run(command, path)
    assert result.returncode == 1 and not result.stdout, (result.stdout, result.stderr)
    assert "缺少闭包声明的包 ['demo-widget']" in result.stderr

    # Namespace dots, case, local version, build tag, compressed Python tag and URL
    # decoration must not hide an actual wheel. No network or signing is involved.
    exact = stem + "DEMO.Widget-2.0%2Blocal-1-py2.py3-none-any.whl?download=1#archive"
    path, _ = _write(tmp_path, [extra, exact], required)
    fixed = _run(command, path)
    assert fixed.returncode == 0, (fixed.stdout, fixed.stderr)
    assert ("1 份配方全部通过" if command == "check_component_recipes.py" else "2 个包") in fixed.stdout


@pytest.mark.parametrize("command", ["check_component_recipes.py", "component_deps_lock.py"])
def test_url_decoration_wheel_tags_and_non_wheels_do_not_supply_distributions(
    tmp_path: Path, command: str,
) -> None:
    stem = "https://example.invalid/pathproject/"
    urls: list[str | dict[str, str]] = [
        stem + "real-1.0-py3-none-any.whl?project=queryproject#fragmentproject",
        stem + "sourceproject-1.0.tar.gz",
        {"url": stem + "rawproject-1.0-py3-none-any.whl", "format": "raw"},
    ]
    required = ["any", "fragmentproject", "pathproject", "py3", "queryproject", "rawproject", "sourceproject"]
    path, _ = _write(tmp_path, urls, ["real", *required])
    result = _run(command, path)
    assert result.returncode == 1 and f"缺少闭包声明的包 {required}" in result.stderr


@pytest.mark.parametrize("command", ["check_component_recipes.py", "component_deps_lock.py"])
@pytest.mark.parametrize("malformed", ["[]", "{", None, [], [None]])
def test_malformed_lock_is_a_diagnostic_not_a_zero_package_pass_or_traceback(
    tmp_path: Path, command: str, malformed: object,
) -> None:
    path, lock = _write(tmp_path, ["https://example.invalid/demo-1.0-py3-none-any.whl"], malformed)
    if isinstance(malformed, str):
        lock.write_text(malformed, encoding="utf-8")
    result = _run(command, path)
    assert result.returncode == 1 and not result.stdout and "deps.lock.json" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("command", ["check_component_recipes.py", "component_deps_lock.py"])
def test_matching_names_do_not_hide_a_stale_digest(tmp_path: Path, command: str) -> None:
    path, _ = _write(tmp_path, ["https://example.invalid/demo-1.0-py3-none-any.whl"], ["demo"])
    path.write_bytes(path.read_bytes().replace(b'"size":1', b'"size":2'))
    result = _run(command, path)
    assert result.returncode == 1 and "recipe_digest" in result.stderr and not result.stdout
