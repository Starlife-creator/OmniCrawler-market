from pathlib import Path

import pytest
import yaml
from catalog_lib.schema import (
    _entry_from_template_market,
    _entry_from_template_yaml,
    _validate_deprecations,
)


def test_deprecation_supports_reason_text_and_existing_replacement():
    entries = [
        {"id": "old", "deprecated": {"reason": "migrate", "replacement": "new"}},
        {"id": "new", "deprecated": "finished"},
    ]
    _validate_deprecations(entries)
    assert entries[0]["deprecated"]["replacement"] == "new"
    assert entries[1]["deprecated"] == "finished"


@pytest.mark.parametrize("entries", [
    [{"id": "old", "deprecated": {}}],
    [{"id": "old", "deprecated": {"reason": "migrate", "replacement": "elsewhere"}}],
    [{"id": "old", "deprecated": {"reason": "migrate", "replacement": "old"}}],
    [
        {"id": "old", "deprecated": {"reason": "migrate", "replacement": "new"}},
        {"id": "new", "deprecated": {"reason": "migrate", "replacement": "old"}},
    ],
])
def test_bad_deprecation_rejected(entries):
    with pytest.raises(ValueError):
        _validate_deprecations(entries)


def test_template_deprecation_is_projected(tmp_path: Path):
    path = tmp_path / "template.yaml"
    path.write_text(yaml.safe_dump({
        "project": {}, "source": {},
        "template": {
            "id": "old", "name": "Old", "version": "1.0.0", "category": "fixture",
            "publisher": "sample", "author_fingerprint": "sample", "license": "fixture",
            "deprecated": {"reason": "stop"},
        },
    }), encoding="utf-8")
    entry, _ = _entry_from_template_yaml(path)
    assert entry["deprecated"] == {"reason": "stop"}


@pytest.mark.parametrize("deprecated", [False, None, 0], ids=["false", "null", "zero"])
def test_market_template_deprecated_false_matches_legacy(tmp_path: Path, deprecated):
    path = tmp_path / "market.yaml"
    path.write_text(yaml.safe_dump({
        "id": "old", "name": "Old", "version": "1.0.0", "category": "fixture",
        "publisher": "sample", "author_fingerprint": "sample", "license": "fixture",
        "summary": "Fixture", "template_file": "templates/old/template.yaml",
        "signature_file": "templates/old/template.yaml.sig", "signature_algorithm": "ed25519",
        "compatible_core": ">=1.0.0", "deprecated": deprecated,
    }), encoding="utf-8")
    if deprecated is False:
        entry, _ = _entry_from_template_market(path)
        _validate_deprecations([entry])
        assert "deprecated" not in entry
    else:
        with pytest.raises(ValueError, match="deprecated"):
            entry, _ = _entry_from_template_market(path)
            _validate_deprecations([entry])


@pytest.mark.parametrize("status", [
    {"revoked": "withdrawn"},
    {"revoked": {"reason": "withdrawn"}},
    {"revoked_versions": ["1.0.0", "2.0.0"]},
])
def test_revoked_successor_loses_link_not_deprecation_reason(status):
    entries = [
        {"id": "old", "deprecated": {"reason": " migrate ", "replacement": " new "}},
        {"id": "new", "version": "2.0.0", **status},
    ]
    _validate_deprecations(entries)
    assert entries[0]["deprecated"] == {"reason": "migrate"}
    assert entries[1] == {"id": "new", "version": "2.0.0", **status}


def test_revocation_of_past_version_does_not_hide_healthy_successor():
    entries = [
        {"id": "old", "deprecated": {"reason": "migrate", "replacement": "new"}},
        {"id": "new", "version": "2.0.0", "revoked_versions": ["1.0.0"]},
    ]
    _validate_deprecations(entries)
    assert entries[0]["deprecated"]["replacement"] == "new"


@pytest.mark.parametrize(("tomb", "online_version", "kept"), [
    ({}, "", False),
    ({"version": "1.0.0"}, "", False),
    ({"version": "2.0.0"}, "2.0.0", False),
    ({"versions": ["1.0.0", "2.0.0"]}, "2.0.0", False),
    ({"versions": ["1.0.0"]}, "2.0.0", True),
])
def test_successor_tombstones_respect_current_version(tomb, online_version, kept):
    entries = [{"id": "old", "deprecated": {"reason": "migrate", "replacement": "new"}}]
    if online_version:
        entries.append({"id": "new", "version": online_version})
    _validate_deprecations(entries, tombstones=[{"id": "new", "reason": "withdrawn", **tomb}])
    expected = {"reason": "migrate", **({"replacement": "new"} if kept else {})}
    assert entries[0]["deprecated"] == expected
