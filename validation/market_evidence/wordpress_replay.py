"""Read-only replay of one signed WordPress fixture. The observation itself is unsigned."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from time import perf_counter_ns
from zipfile import ZipFile

import omnicrawler
from omnicrawler.services.delivery_views import load_unique_json
from omnicrawler.services.template_verification import verify_fixture
from omnicrawler.templates.template_catalog import TemplateCatalog
from omnicrawler.templates.verification import VerificationStore, digest

MARKET = Path(__file__).resolve().parents[2]
HOST = MARKET.parent / "OmniCrawler"
sys.path.insert(0, str(MARKET / "tools"))
from catalog_lib.signing import _verify_package_manifest_entry, verify_against_roots
from component_runtime_evidence import _git, provenance

ENTRY = "cms/market/wordpress-rest"
CATALOG = MARKET / "catalog.json"
SOURCE = Path(omnicrawler.__file__).resolve().parents[2]
PUBLIC_KEY = SOURCE / "configs/plugin_trust.pub.pem"
FILES = ("template.yaml", "sample/fixture.json", "sample/body.txt", "sample/expected.json")
MAX_BYTES = 2 * 1024 * 1024


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _read(path, limit=MAX_BYTES):
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("input_too_large")
    return data


def _package(template_id):
    # Use exactly the verified byte string, not a second read of a mutable catalogue.
    raw = _read(CATALOG, 8 * MAX_BYTES)
    ok, _ = verify_against_roots(MARKET, raw, _read(MARKET / "catalog.json.sig"), trust_source=str(PUBLIC_KEY))
    if not ok:
        raise ValueError("invalid_catalog_signature")
    catalog = load_unique_json(raw)
    matches = [e for e in catalog["templates"] if e["id"] == template_id]
    if len(matches) != 1 or not matches[0].get("package_manifest_file"):
        raise ValueError("no_unique_signed_template")
    entry = matches[0]
    _verify_package_manifest_entry(MARKET, entry, str(PUBLIC_KEY), kind="template", require_maintainer=True)
    manifest = MARKET / entry["package_manifest_file"]
    data = _read(manifest)
    if _sha(data) != entry["package_manifest_sha256"] or (MARKET / entry["template_file"]) != manifest.parent / "template.yaml":
        raise ValueError("wrong_package")
    return _sha(raw), entry, manifest.parent, load_unique_json(data)["files"]


def _inputs(folder, pins):
    material = {}
    for name in FILES:
        path = (folder / name).resolve()
        if not path.is_relative_to(folder.resolve()) or not path.is_file():
            raise ValueError("missing_signed_input")
        data = _read(path)
        if pins.get(name) != "sha256:" + _sha(data):
            raise ValueError("unsigned_or_changed_input")
        material[name] = data
    return material


def _verify_archive(root, commit):
    """Compare actual imported source to Git's archive bytes (honors tracked EOL attributes)."""
    if not re.fullmatch("[a-f0-9]{40}", commit):
        raise ValueError("need_full_git_commit")
    extra = ("uv.lock", "pyproject.toml", "configs/plugin_trust.pub.pem")
    result = subprocess.run(
        ["git", "-C", str(HOST), "archive", "--format=zip", commit, "--", "src/omnicrawler", *extra],
        check=True, capture_output=True, timeout=30,
    )
    files = {p.relative_to(root).as_posix() for p in (root / "src/omnicrawler").rglob("*") if p.is_file()}
    files.update(extra)
    with ZipFile(BytesIO(result.stdout)) as archive:
        if archive.comment != commit.encode() or files != {p.filename for p in archive.infolist() if not p.is_dir()}:
            raise ValueError("archive_members_differ")
        for name in files:
            path = (root / name).resolve()
            if not path.is_relative_to(root) or path.read_bytes() != archive.read(name):
                raise ValueError("archive_bytes_differ")


def _environment(commit):
    src = (SOURCE / "src/omnicrawler").resolve()
    if Path(omnicrawler.__file__).resolve() != src / "__init__.py":
        raise ValueError("use_source_checkout")
    origin = provenance(CATALOG)
    if commit is not None:
        _verify_archive(SOURCE, commit)
        state = "archive_verified"
    else:
        if SOURCE != HOST.resolve():
            raise ValueError("pin_the_archive_commit")
        # Tracked dirty alone misses new source files. Never assign an unclean run to HEAD.
        changes = _git(HOST, "status", "--porcelain", "--untracked-files=all", "--", "src/omnicrawler", "uv.lock")
        clean = origin["host_tracked_dirty"] is False and changes == "" and origin["host_commit"] is not None
        state = "clean" if clean else "dirty" if changes or origin["host_tracked_dirty"] else "unknown"
        commit = origin["host_commit"] if clean else None
    tree = hashlib.sha256()
    for path in sorted(src.rglob("*.py"), key=lambda p: p.relative_to(src).as_posix()):
        if not path.resolve().is_relative_to(src):
            raise ValueError("unbound_host_source")
        tree.update(path.relative_to(src).as_posix().encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return {
        **{k: origin[k] for k in ("catalog_sha256", "host_version", "os", "machine", "python", "python_abi")},
        "host_commit": commit, "host_state": state,
        "host_python_tree_sha256": tree.hexdigest(),
        "lock_sha256": _sha((SOURCE / "uv.lock").read_bytes()),
        "catalog_commit": _git(MARKET, "log", "-1", "--format=%H", "--", "catalog.json", "catalog.json.sig")
        if _git(MARKET, "status", "--porcelain", "--", "catalog.json", "catalog.json.sig") == "" else None,
        "adapter_sha256": _sha(Path(__file__).read_bytes()),
    }


def observe(commit=None):
    environment = _environment(commit)
    catalog_hash, entry, folder, pins = _package(ENTRY)
    material = _inputs(folder, pins)
    fixture = load_unique_json(material["sample/fixture.json"])
    truth = load_unique_json(material["sample/expected.json"])
    templates = TemplateCatalog(folder)
    params = fixture["parameters"]
    if templates.render(ENTRY, params)["extract"]["mode"] != "json":
        raise ValueError("wrong_processor")
    start = perf_counter_ns()
    report = verify_fixture(
        templates, ENTRY, fixture["url"], folder / "sample/body.txt", folder / "sample/expected.json",
        values=params, store=VerificationStore(Path(":memory:")),
    )
    elapsed = perf_counter_ns() - start
    if _inputs(folder, pins) != material or _environment(commit) != environment or catalog_hash != environment["catalog_sha256"]:
        raise ValueError("inputs_changed_during_replay")
    if (report["network_accessed"] is not False or report["boundary"] != "builtin_processor_output"
            or report["template_id"] != ENTRY or report["template_version"] != entry["version"]
            or report["input_sha256"] != _sha(material["sample/body.txt"]) or report["expected_sha256"] != digest(truth)):
        raise ValueError("fixture_binding_mismatch")
    if report["ok"] and (not truth or report["actual_records"] != len(truth) or report["actual_sha256"] != digest(truth)):
        raise ValueError("fixture_result_mismatch")
    facts = {
        "schema_version": 1, "environment": environment,
        "subject": {"kind": "template", "id": ENTRY, "version": entry["version"],
                    "package_manifest_sha256": entry["package_manifest_sha256"],
                    "inputs_sha256": {name: _sha(data) for name, data in material.items()}},
        "scenario": {"id": "wordpress-rest-fixed-json-v1", "provider": "builtin.JSONProcessor",
                     "parameters_sha256": report["parameters_sha256"], "boundary": report["boundary"]},
        "checked_at": report["checked_at"], "fixture_elapsed_ns": elapsed, "valid_for_days": 90,
        "checks": {"fixture_replay": report["status"], "network_accessed": False,
                   "installation": "not_run", "worker_smoke": "not_run", "business": "not_run", "live": "not_run"},
        "rows": {"expected": len(truth), "actual": report.get("actual_records"),
                 "expected_sha256": report["expected_sha256"], "actual_sha256": report.get("actual_sha256")},
    }
    return {"observation": facts, "sha256": _sha(_canonical(facts)),
            "receipt_signature": "unsigned", "trusted_badge": False}


def _compare(claim, replay):
    """Compare deterministic facts only. A re-computable checksum is not a signature."""
    if (not isinstance(claim, dict) or set(claim) != set(replay) or claim.get("trusted_badge") is not False
            or claim.get("receipt_signature") != "unsigned"):
        raise ValueError("untrusted_envelope")
    facts = claim["observation"]
    if not isinstance(facts, dict) or _sha(_canonical(facts)) != claim["sha256"]:
        raise ValueError("observation_digest_mismatch")
    now = datetime.now(UTC)
    checked = datetime.fromisoformat(facts["checked_at"])
    if checked.tzinfo is None or not timedelta(0) <= now - checked <= timedelta(days=90):
        raise ValueError("expired_or_future")
    elapsed = facts["fixture_elapsed_ns"]
    if type(elapsed) is not int or elapsed < 0:
        raise ValueError("invalid_elapsed")
    expected = {**replay["observation"], "checked_at": facts["checked_at"], "fixture_elapsed_ns": elapsed}
    if _canonical(facts) != _canonical(expected) or expected["checks"]["fixture_replay"] != "passed":
        raise ValueError("not_reproduced")
    return {"local_fixture_reproduced": True, "receipt_signature": "unsigned", "trusted_badge": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", type=Path, help="Re-run locally and compare one observation")
    parser.add_argument("--host-commit", help="Compare imported snapshot against the full host Git commit")
    args = parser.parse_args()
    try:
        claim = load_unique_json(_read(args.check, 64 * 1024)) if args.check else None
        replay = observe(args.host_commit)
        output = _compare(claim, replay) if args.check else replay
        ok = replay["observation"]["checks"]["fixture_replay"] == "passed"
    except (ValueError, KeyError, OSError, TypeError, RecursionError, OverflowError, subprocess.SubprocessError) as exc:
        output = {"error": type(exc).__name__, "trusted_badge": False}
        ok = False
    print(json.dumps(output, sort_keys=True))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
