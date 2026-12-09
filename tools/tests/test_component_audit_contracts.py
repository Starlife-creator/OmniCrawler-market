"""Regressions for host-specific market evidence. No network or production keys."""
import hashlib
import json
import subprocess
from pathlib import Path

import pytest
import verify_components_runnable as runnable
from catalog_lib.build import _entry_from_component_recipe
from check_component_recipes import declared_wheel_cells
from discovery.build import _template_evidence, build_site

ROOT = Path(__file__).resolve().parents[2]


def test_worker_timeout_does_not_hide_later_components_or_json(tmp_path, monkeypatch):
    root = tmp_path / "components"
    installed_at = tmp_path / "installed"
    installed_at.mkdir()
    for cid, skip in (("a-install-timeout", False), ("b-probe-timeout", False), ("c-final", True)):
        path = root / cid
        path.mkdir(parents=True)
        (path / "recipe.json").write_text(json.dumps({"smoke": {"timeout_seconds": 3, "skip_run": skip}}))
    def run(command, cwd, timeout):
        if "run" in command or "a-install-timeout" in "".join(command):
            raise subprocess.TimeoutExpired(command, timeout)
        return subprocess.CompletedProcess(command, 0, stdout=f"安装到：{installed_at}", stderr="")
    monkeypatch.setattr(runnable, "_run", run)
    monkeypatch.setattr(runnable, "provenance", lambda _: {})
    out = tmp_path / "report.json"
    assert runnable.main(["--root", str(root), "--report", str(out)]) == 1
    report = json.loads(out.read_bytes())
    assert not report["ok"]
    assert [(cid, stage) for cid, stage, _ in report["failures"]] == [
        ("a-install-timeout", "装配"), ("b-probe-timeout", "运行")]
    assert "1800" in report["failures"][0][2] and "3" in report["failures"][1][2]
    assert report["evidence_level"]["c-final"] == "installation_only"


def test_public_component_identity_is_verified_not_just_copied(tmp_path):
    import shutil

    source = ROOT / "components/ocr/ocr-rapidocr"
    target = tmp_path / "components/ocr/ocr-rapidocr"
    shutil.copytree(source, target)
    valid = _entry_from_component_recipe(target / "recipe.json")
    assert valid["creator_fingerprint"] == json.loads((source / "creator.identity").read_bytes())["key_fingerprint"]
    assert valid["artifact_selection_version"] == 1
    assert any(a.get("platforms") for a in valid["artifacts"])
    sig = target / "package.manifest.creator.sig"
    data = sig.read_bytes()
    sig.write_bytes(bytes([data[0] ^ 1]) + data[1:])
    with pytest.raises(ValueError, match="签名无效"):
        _entry_from_component_recipe(target / "recipe.json")


def test_files_on_opposite_platforms_cannot_prove_a_cartesian_product():
    recipe = json.loads((ROOT / "candidates/components/ocr-rapidocr/1.0.4/recipe.json").read_bytes())
    assert not declared_wheel_cells(recipe)
    recipe.pop("platform_architectures")
    errors = declared_wheel_cells(recipe)
    assert len(errors) == 1 and "windows/aarch64" in errors[0]
    assert all(name in errors[0] for name in ("numpy", "onnxruntime", "opencv-python", "pillow", "pyclipper", "pyyaml", "shapely"))


def test_template_sample_kind_and_plugin_floor_come_from_pinned_bytes(tmp_path):
    import yaml

    base = tmp_path / "demo"
    (base / "sample").mkdir(parents=True)
    entry = {"id": "topic/demo", "version": "1.0.0", "template_file": "demo/template.yaml",
             "package_manifest_file": "demo/package.manifest.json"}
    document = {"template": {"required_plugins": [{"id": "csv-to-records", "version": ">=1.0.2"}]},
                "extract": {"mode": "csv-to-records"}}
    blobs = {"template.yaml": yaml.safe_dump(document).encode(), "sample/fixture.json": b'{"url":"https://example.invalid","verification_kind":"specialized"}',
             "sample/body.txt": b"a,b", "sample/expected.json": b"[]"}
    for name, data in blobs.items():
        (base / name).write_bytes(data)
    manifest = {"package_type": "template", "package_id": entry["id"], "version": entry["version"],
                "files": {n: "sha256:" + hashlib.sha256(b).hexdigest() for n, b in blobs.items()}}
    raw = json.dumps(manifest).encode()
    (base / "package.manifest.json").write_bytes(raw)
    entry["package_manifest_sha256"] = hashlib.sha256(raw).hexdigest()
    catalog = {"templates": [entry], "plugins": [{"id": "csv-to-records"}]}
    page = build_site(catalog, registry_root=tmp_path)["topic/demo.html"]
    assert 'href="../csv-to-records.html"' in page and "&gt;=1.0.2" in page
    assert "已含专用流程样本" in page
    (base / "sample/body.txt").write_bytes(b"different")
    assert "未核验" in _template_evidence(entry, tmp_path, {"csv-to-records": "1.0.3"})[0]
    entry["package_manifest_sha256"] = "0" * 64
    assert _template_evidence(entry, tmp_path, {"csv-to-records": "1.0.3"})[1] is None


def test_pages_upload_and_deploy_choose_the_same_attempt_and_require_a_report():
    import yaml

    job = yaml.safe_load((ROOT / ".github/workflows/deploy-pages.yml").read_bytes())["jobs"]["deploy"]
    upload = next(step for step in job["steps"] if "upload-pages-artifact@" in step.get("uses", ""))
    deploy = next(step for step in job["steps"] if "deploy-pages@" in step.get("uses", ""))
    assert upload["with"]["name"] == deploy["with"]["artifact_name"]
    assert "github.run_attempt" in deploy["with"]["artifact_name"]
    verify = yaml.safe_load((ROOT / ".github/workflows/components-runnable.yml").read_bytes())
    uploads = [step for job in verify["jobs"].values() for step in job["steps"]
               if "upload-artifact@" in step.get("uses", "") and step.get("with", {}).get("path") == "components-runnable-report.json"]
    assert len(uploads) == 1 and uploads[0]["if"] == "always()"
    assert uploads[0]["with"]["if-no-files-found"] == "error"
