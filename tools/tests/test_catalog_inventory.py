# SPDX-License-Identifier: MIT
"""Evidence reconciliation must follow typed IDs and content, not just totals or version labels."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from catalog_inventory import changes, inventory, main


def entry(ident, gate=">=1.3.2", **kwargs):
    return {"id": ident, "version": "1.0.0", "compatible_core": gate, **kwargs}


def write(path: Path, plugins=(), components=(), templates=(), **metadata) -> Path:
    path.write_text(
        json.dumps(
            dict(
                plugins=plugins, components=components, templates=templates, **metadata
            )
        ),
        encoding="utf-8",
    )
    return path


def test_gate_never_implies_that_an_item_ran_and_missing_is_not_eligible(tmp_path):
    path = write(
        tmp_path / "catalog.json",
        [entry("shared")],
        [{"id": "shared", "version": "1.0.0"}],
        [entry("z", ">=1.0.0,<2.0.0")],
    )
    old = inventory(path, "1.3.1")
    new = inventory(path, "1.3.2")
    assert old["counts"] == {"plugins": 1, "components": 1, "templates": 1}
    assert [(r["kind"], r["id"], r["host_gate"]) for r in old["items"]] == [
        ("component", "shared", "not_declared"),
        ("plugin", "shared", "excludes"),
        ("template", "z", "matches"),
    ]
    assert new["items"][1]["host_gate"] == "matches"
    assert changes(old["items"], new["items"]) == []


def test_items_are_independent_of_order_json_format_and_catalog_release_metadata(
    tmp_path,
):
    a, b = entry("a", summary="example"), entry("b")
    old = write(tmp_path / "a.json", [b, a], sequence=1)
    new = write(tmp_path / "b.json", [dict(reversed(list(a.items()))), b], sequence=2)
    before, after = inventory(old, None), inventory(new, None)
    assert before["catalog_sha256"] != after["catalog_sha256"]
    assert before["items"] == after["items"]
    assert changes(before["items"], after["items"]) == []


def test_equal_count_same_version_substitution_and_metadata_change(tmp_path, capsys):
    old = write(
        tmp_path / "old.json", [entry("gone"), entry("kept", dependencies=["a"])]
    )
    new = write(
        tmp_path / "new.json", [entry("new"), entry("kept", dependencies=["b"])]
    )
    assert main(["--catalog", str(new), "--baseline", str(old)]) == 1
    deltas = json.loads(capsys.readouterr().out)["changes"]
    assert [(d["id"], d["change"]) for d in deltas] == [
        ("gone", "removed"),
        ("kept", "changed"),
        ("new", "added"),
    ]
    assert deltas[1]["before_sha256"] != deltas[1]["after_sha256"]
    assert main(["--catalog", str(new), "--baseline", str(new)]) == 0
    assert json.loads(capsys.readouterr().out)["changes"] == []


@pytest.mark.parametrize(
    "source",
    [
        '{"plugins":[],"plugins":[],"components":[],"templates":[]}',
        '{"plugins":[],"templates":[]}',
        json.dumps(
            {"plugins": [entry("a"), entry("a")], "components": [], "templates": []}
        ),
        json.dumps(
            {"plugins": [entry("a", "invalid")], "components": [], "templates": []}
        ),
        json.dumps({"plugins": [{"id": "a"}], "components": [], "templates": []}),
    ],
)
def test_invalid_input_does_not_report_success(tmp_path, capsys, source):
    path = tmp_path / "invalid.json"
    path.write_text(source, encoding="utf-8")
    assert main(["--catalog", str(path)]) == 2
    captured = capsys.readouterr()
    assert not captured.out and captured.err.startswith("catalog inventory:")


def test_runtime_obligation_is_independent_for_each_declared_role(tmp_path):
    path = write(
        tmp_path / "roles.json",
        [
            entry("dual", ">=1.0.0", plugin_types=["processor", "parser"]),
            entry("future", plugin_types=["parser"]),
            entry("unspecified", ">=1.0.0"),
        ],
    )
    current = inventory(path, "1.3.1")
    rows = current["declared_plugin_roles"]
    assert [(row["id"], row["role"], row["evidence_status"]) for row in rows] == [
        ("dual", "parser", "needs_runtime"),
        ("dual", "processor", "needs_runtime"),
        ("future", "parser", "requires_version_rejection"),
    ]
    assert rows[0]["entry_sha256"] == rows[1]["entry_sha256"]
    assert rows[0]["entry_sha256"] != rows[2]["entry_sha256"]


def _public_release():
    root = Path(__file__).resolve().parents[2]
    return root / "catalog.json", root / "keys" / "plugin_trust.pub.pem"


def test_signed_catalog_uses_real_material_and_does_not_upgrade_runtime():
    catalog, trust = _public_release()
    inputs = (catalog, catalog.with_name("catalog.json.sig"), trust)
    before = [path.read_bytes() for path in inputs]
    legacy = inventory(catalog, "1.3.2")
    signed = inventory(catalog, "1.3.2", trust_key=trust)
    evidence = signed.pop("signed_evidence")
    assert legacy == signed
    assert evidence["catalog_signature_status"] == "verified_with_explicit_public_key"
    counts = evidence["sample_channels"]
    assert all(counts[name] > 0 for name in ("standard_fixed_sample", "specialized_fixed_sample"))
    assert sum(counts.values()) == legacy["counts"]["templates"]
    rows = evidence["items"]
    assert len(rows) == sum(legacy["counts"][key] for key in ("templates", "components"))
    assert len({(row["kind"], row["id"]) for row in rows}) == len(rows)
    assert {row["host_execution_status"] for row in rows} == {"not_run"}
    hashes = {(row["kind"], row["id"]): row["entry_sha256"] for row in legacy["items"]}
    assert all(row["entry_sha256"] == hashes[row["kind"], row["id"]] for row in rows)
    verified = [r for r in rows if r.get("sample_originals_status") == "verified"]
    assert all(r["package_manifest_status"] == "verified_with_package_signatures" for r in verified)
    assert len(verified) >= counts["standard_fixed_sample"] + counts["specialized_fixed_sample"]
    actual = verified[0]
    entry = next(row for row in json.loads(before[0])["templates"] if row["id"] == actual["id"])
    folder = (catalog.parent / entry["package_manifest_file"]).parent / "sample"
    assert actual["sample_original_sha256"] == {
        name: hashlib.sha256((folder / name).read_bytes()).hexdigest()
        for name in ("body.txt", "expected.json", "fixture.json")
    }
    for row in (r for r in rows if r["kind"] == "component"):
        assert row["catalog_recipe_sha256"]
        assert row["package_manifest_status"] == (
            "pin_declared_not_verified" if row["catalog_package_manifest_sha256"] else "not_pinned"
        )
    assert [path.read_bytes() for path in inputs] == before


def test_signed_flag_refuses_a_valid_unsigned_inventory_with_an_unrelated_signature(tmp_path, capsys):
    old, trusted = _public_release()
    source = write(tmp_path / "own-catalog.json", components=[entry("toy")])
    source.with_name("own-catalog.json.sig").write_bytes(old.with_name("catalog.json.sig").read_bytes())
    assert main(["--catalog", str(source)]) == 0
    assert "signed_evidence" not in json.loads(capsys.readouterr().out)
    assert main(["--catalog", str(source), "--trust-key", str(trusted)]) == 2
    rejected = capsys.readouterr()
    assert not rejected.out and "catalog signature" in rejected.err


def test_signed_catalog_does_not_report_samples_if_package_files_are_absent(tmp_path, capsys):
    original, trusted = _public_release()
    source = tmp_path / original.name
    source.write_bytes(original.read_bytes())
    source.with_name("catalog.json.sig").write_bytes(original.with_name("catalog.json.sig").read_bytes())
    assert main(["--catalog", str(source), "--trust-key", str(trusted)]) == 2
    rejected = capsys.readouterr()
    assert not rejected.out and "manifest" in rejected.err


def test_explicit_untrusted_key_never_falls_back_to_market_root(tmp_path, capsys):
    original, _ = _public_release()
    invalid = tmp_path / "not-a-public-key.pem"
    invalid.write_text("not a trusted public key", encoding="ascii")
    assert main(["--catalog", str(original), "--trust-key", str(invalid)]) == 2
    assert not capsys.readouterr().out
