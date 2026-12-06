from pathlib import Path

import pytest
import yaml
from catalog_lib.schema import _entry_from_template_yaml, _validate_deprecations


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
