"""A current catalog entry must identify the exact manifest the client will install."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from catalog_lib.signing import (
    _read_catalog_manifest,
    _verify_package_manifest_entry,
    _verify_signatures,
)

REGISTRY = Path(__file__).resolve().parents[2]


def _current_entry(group: str) -> dict:
    return next(
        entry for entry in json.loads((REGISTRY / "catalog.json").read_bytes())[group]
        if entry.get("package_manifest_file") and entry.get("maintainer_package_signature_file")
    )


@pytest.fixture
def sample(tmp_path: Path) -> tuple[dict, dict, Path]:
    # Ordinary sample metadata only: no payload, signing key, or signature is needed.
    rel = "plugins/demo/versions/1.2.0/package.manifest.json"
    path = tmp_path / rel
    path.parent.mkdir(parents=True)
    manifest = {"package_type": "plugin", "package_id": "demo", "version": "1.2.0", "name": "示例"}
    data = (json.dumps(manifest, ensure_ascii=False) + "\n").encode("utf-8")
    path.write_bytes(data)
    entry = {
        "id": "demo", "version": "1.2.0", "package_manifest_file": rel,
        "package_manifest_sha256": hashlib.sha256(data).hexdigest(),
    }
    return entry, manifest, path


def test_hashes_raw_bytes_not_reserialized_json(sample: tuple[dict, dict, Path]) -> None:
    entry, manifest, path = sample
    assert _read_catalog_manifest(entry, "plugin", path) == (manifest, path.read_bytes())
    data = path.read_bytes().replace(b"\n", b"\r\n")
    path.write_bytes(data)
    assert json.loads(data) == manifest
    with pytest.raises(ValueError) as err:
        _read_catalog_manifest(entry, "plugin", path)
    message = str(err.value)
    assert "demo@1.2.0" in message and entry["package_manifest_file"] in message
    assert entry["package_manifest_sha256"] in message
    assert hashlib.sha256(data).hexdigest() in message
    assert path.read_bytes() == data


@pytest.mark.parametrize("bad_pin", [None, 1, "", "f" * 63, "F" * 64, "sha256:" + "f" * 64])
def test_current_entry_requires_a_lowercase_hex_pin(
    sample: tuple[dict, dict, Path], bad_pin: object,
) -> None:
    entry, _, path = sample
    if bad_pin is None:
        del entry["package_manifest_sha256"]
    else:
        entry["package_manifest_sha256"] = bad_pin
    with pytest.raises(ValueError, match="package_manifest_sha256 必须"):
        _read_catalog_manifest(entry, "plugin", path)


@pytest.mark.parametrize(
    ("field", "value"), [("package_type", "template"), ("package_id", "other"), ("version", "1.1.0")],
)
def test_a_matching_digest_does_not_prove_the_catalog_names_the_right_release(
    sample: tuple[dict, dict, Path], field: str, value: str,
) -> None:
    entry, manifest, path = sample
    data = json.dumps({**manifest, field: value}).encode()
    path.write_bytes(data)
    entry["package_manifest_sha256"] = hashlib.sha256(data).hexdigest()
    with pytest.raises(ValueError, match=rf"manifest\.{field} 与目录条目不一致"):
        _read_catalog_manifest(entry, "plugin", path)


@pytest.mark.parametrize("raw", [b"[]", b"{", b"\xff"])
def test_malformed_manifest_is_reported_by_item(sample: tuple[dict, dict, Path], raw: bytes) -> None:
    entry, _, path = sample
    path.write_bytes(raw)
    entry["package_manifest_sha256"] = hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError, match=r"demo@1\.2\.0"):
        _read_catalog_manifest(entry, "plugin", path)


@pytest.mark.parametrize("group", ["plugins", "templates"])
@pytest.mark.parametrize("strict", [False, True])
def test_both_catalog_checks_reject_stale_pin_on_an_otherwise_real_package(
    group: str, strict: bool,
) -> None:
    # Exercise the real group dispatcher and current-release verifier. Change only an
    # in-memory copy of one catalog row; all public on-disk fixtures stay untouched.
    current = _current_entry(group)
    previous = hashlib.sha256(b"an earlier manifest").hexdigest()
    assert previous != current["package_manifest_sha256"]
    catalog = {group: [{**current, "package_manifest_sha256": previous}]}
    with pytest.raises(ValueError, match="package_manifest_sha256 不一致"):
        _verify_signatures(REGISTRY, catalog, None, require_maintainer=strict)


@pytest.mark.parametrize("group", ["plugins", "templates"])
def test_matching_reference_does_not_replace_the_signature_check(group: str) -> None:
    current = _current_entry(group)
    with pytest.raises(ValueError, match="维护者整包签名无效"):
        _verify_signatures(REGISTRY, {group: [current]}, "not a public key", require_maintainer=True)


def test_legacy_entry_does_not_infer_a_whole_package_path(tmp_path: Path) -> None:
    # The single-file signature checks remain the caller's responsibility. Some old
    # templates have a digest but do not advertise a whole-package manifest path.
    entry = {"id": "old", "version": "1.0.0", "package_manifest_sha256": "0" * 64}
    _verify_package_manifest_entry(tmp_path, entry, "", kind="template", require_maintainer=True)
