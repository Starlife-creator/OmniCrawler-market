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

def test_plugin_package_inventory_is_explicit_and_fail_closed(
    tmp_path, monkeypatch, capsys,
):
    import sys
    from types import ModuleType

    trust = tmp_path / "explicit-public-root"
    published = bytes(range(64))
    pin = "a" * 64
    exact_entry = entry(
        "parser-demo", ">=1.0.0", package_manifest_sha256=pin,
        package_manifest_file="plugins/parser-demo/package.manifest.json",
        plugin_types=["parser"],
    )
    current = tmp_path / "catalog.json"
    baseline = tmp_path / "old.json"
    accepted_catalog_bytes = set()
    catalog_seen = []
    package_seen = []

    def approved_catalog(path, entries):
        data = write(path, entries).read_bytes()
        path.with_suffix(".json.sig").write_bytes(published)
        accepted_catalog_bytes.add(data)
        return data

    def verify_catalog(registry, data, received, *, trust_source):
        assert registry == tmp_path and trust_source == str(trust)
        catalog_seen.append(data)
        return data in accepted_catalog_bytes and received == published, None

    def verify_package(registry, received, trust_source, *, kind, require_maintainer):
        assert registry == tmp_path.resolve() and trust_source == str(trust)
        assert kind == "plugin" and require_maintainer is True
        package_seen.append(received)
        if received != exact_entry:
            raise ValueError("exact package proof failed")

    package_module = ModuleType("catalog_lib")
    fake_signing = ModuleType("catalog_lib.signing")
    fake_signing.verify_against_roots = verify_catalog
    fake_signing._verify_package_manifest_entry = verify_package
    monkeypatch.setitem(sys.modules, "catalog_lib", package_module)
    monkeypatch.setitem(sys.modules, "catalog_lib.signing", fake_signing)

    legacy = entry("legacy", ">=1.0.0", plugin_types=["exporter"])
    wrong_pin = {**exact_entry, "package_manifest_sha256": "b" * 64}
    before_bytes = approved_catalog(baseline, [legacy, wrong_pin])
    after_bytes = approved_catalog(current, [legacy, exact_entry])
    unsigned = inventory(current, "1.3.2")
    assert not catalog_seen and not package_seen and "signed_evidence" not in unsigned

    ordinary = inventory(current, "1.3.2", trust_key=trust)
    assert package_seen == []  # Original signed inventory needs no plugin material.
    assert "plugin_packages" not in ordinary["signed_evidence"]
    cli = ["--catalog", str(current), "--baseline", str(baseline), "--host-version", "1.3.2"]
    assert main([*cli, "--trust-key", str(trust)]) == 1  # Exact catalogue entry changed.
    legacy_comparison = json.loads(capsys.readouterr().out)
    assert legacy_comparison["changes"][0]["id"] == "parser-demo"
    assert "plugin_packages" not in legacy_comparison["signed_evidence"]
    assert catalog_seen == [after_bytes, after_bytes, before_bytes] and not package_seen

    with pytest.raises(ValueError, match="requires an explicit trust key"):
        inventory(tmp_path / "absent.json", None, verify_plugin_packages=True)
    with pytest.raises(SystemExit) as exc:
        main(["--verify-plugin-packages"])
    assert exc.value.code == 2 and "--verify-plugin-packages requires --trust-key" in capsys.readouterr().err
    assert main([*cli, "--trust-key", str(trust), "--verify-plugin-packages"]) == 1
    enhanced_comparison = json.loads(capsys.readouterr().out)
    assert catalog_seen[-2:] == [after_bytes, before_bytes] and package_seen == [exact_entry]
    proofs = enhanced_comparison["signed_evidence"].pop("plugin_packages")
    assert enhanced_comparison == legacy_comparison
    assert proofs == [
        {
            "kind": "plugin", "id": "legacy", "version": "1.0.0",
            "entry_sha256": unsigned["declared_plugin_roles"][0]["entry_sha256"],
            "catalog_package_manifest_sha256": None,
            "package_manifest_status": "not_pinned",
            "host_execution_status": "not_run",
        },
        {
            "kind": "plugin", "id": "parser-demo", "version": "1.0.0",
            "entry_sha256": unsigned["declared_plugin_roles"][1]["entry_sha256"],
            "catalog_package_manifest_sha256": pin,
            "package_manifest_status": "verified_with_package_signatures",
            "host_execution_status": "not_run",
        },
    ]

    with pytest.raises(ValueError, match="exact package proof failed"):
        inventory(baseline, "1.3.2", trust_key=trust, verify_plugin_packages=True)
    assert package_seen == [exact_entry, wrong_pin]
    no_reference = dict(exact_entry)
    del no_reference["package_manifest_file"]
    approved_catalog(current, [no_reference])
    with pytest.raises(ValueError, match="missing catalog package manifest reference"):
        inventory(current, "1.3.2", trust_key=trust, verify_plugin_packages=True)
    assert package_seen == [exact_entry, wrong_pin]
    write(current, [dict(exact_entry, plugin_types=["exporter"])])
    # The changed catalog was not the input verified under the represented root.
    with pytest.raises(ValueError, match="catalog signature"):
        inventory(current, "1.3.2", trust_key=trust, verify_plugin_packages=True)
    assert package_seen == [exact_entry, wrong_pin]
