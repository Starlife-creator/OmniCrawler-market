# SPDX-License-Identifier: MIT
"""Evidence reconciliation must follow typed IDs and content, not just totals or version labels."""

from __future__ import annotations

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
