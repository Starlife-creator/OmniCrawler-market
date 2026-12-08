"""A test-only signed registry rehearses delivery and byte-for-byte sample verification."""
from __future__ import annotations

import json
import os
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from omnicrawler.plugins.identity import UserIdentity
from omnicrawler.plugins.market_client import (
    download_template_and_verify,
    fetch_catalog_verified,
    verify_installed_template,
)
from omnicrawler.plugins.package_manifest import (
    CREATOR_SIGNATURE_NAME,
    MAINTAINER_SIGNATURE_NAME,
    MANIFEST_NAME,
    sign_creator_package,
)
from omnicrawler.services.market_template_trial import preview_sample, sample_present

HERE = Path(__file__).resolve().parent
MARKET = HERE.parents[1]
HOST_KEY = MARKET.parent / "OmniCrawler/configs/plugin_trust.pub.pem"
SPECIALIZED = {
    "environment/market/openmeteo-weather",
    "science/market/arxiv-oai",
    "transport/market/gtfs-static",
    "transport/market/gtfs-stops",
}


@pytest.fixture(scope="module")
def stage(tmp_path_factory):
    root = tmp_path_factory.mktemp("sample-publish-rehearsal")
    test_signer = root / "test-key.pem"
    maker = Ed25519PrivateKey.generate()
    test_signer.write_bytes(maker.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    author = UserIdentity("fixture", Ed25519PrivateKey.generate(), datetime.now(UTC))
    source_key = Path(os.environ.get("OMNI_TEMPLATE_TRUST_KEY", str(HOST_KEY))).resolve()
    if not source_key.is_file():
        raise ValueError("provide the independent host public key in OMNI_TEMPLATE_TRUST_KEY")
    baseline = Path(os.environ.get("OMNI_TEMPLATE_MARKET_BASELINE", str(MARKET))).resolve()
    original = fetch_catalog_verified(str(baseline), str(source_key))
    # This is an author's rehearsal against the historical source versions.
    # Use verify_samples.py to test the current signed catalog after publication.
    if original["sequence"] != 1791080387:
        pytest.skip("author rehearsal requires the signed fd2e96d snapshot; set OMNI_TEMPLATE_MARKET_BASELINE")
    entries = {}
    for source in original["templates"]:
        tid = source["id"]
        prior = download_template_and_verify(tid, str(baseline), root / "official", str(source_key))
        if sample_present(prior.parent):
            continue
        overlay = HERE / tid / "sample"
        if not sample_present(overlay.parent):
            raise AssertionError(f"no sample overlay for {tid}")
        major, minor, patch = map(int, re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", source["version"]).groups())
        next_version = f"{major}.{minor}.{patch+1}"
        rel = f"templates/{tid}/{next_version}"
        staged = root / rel
        staged.mkdir(parents=True)
        raw = yaml.safe_load(prior.read_bytes())
        raw["template"].update(
            version=next_version, publisher=author.username,
            author_fingerprint=author.key_fingerprint,
        )
        (staged / "template.yaml").write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf8")
        shutil.copyfile(baseline / source["description_file"], staged / "listing.md")
        shutil.copytree(overlay, staged / "sample")
        verified = sign_creator_package(staged, package_type="template", package_id=tid,
                                        version=next_version, identity=author, legacy_target="template.yaml")
        (staged / MAINTAINER_SIGNATURE_NAME).write_bytes(maker.sign((staged / MANIFEST_NAME).read_bytes()))
        (staged / "template.yaml.sig").write_bytes(maker.sign((staged / "template.yaml").read_bytes()))
        entries[tid] = {
            **source, "version": next_version, "publisher": author.username,
            "author_fingerprint": author.key_fingerprint,
            "template_file": f"{rel}/template.yaml", "signature_file": f"{rel}/template.yaml.sig",
            "description_file": f"{rel}/listing.md",
            "creator_identity_file": f"{rel}/creator.identity",
            "creator_signature_file": f"{rel}/creator.sig",
            "package_manifest_file": f"{rel}/{MANIFEST_NAME}",
            "creator_package_signature_file": f"{rel}/{CREATOR_SIGNATURE_NAME}",
            "maintainer_package_signature_file": f"{rel}/{MAINTAINER_SIGNATURE_NAME}",
            "package_manifest_sha256": verified.manifest_sha256,
        }
    assert len(entries) == 22
    data = json.dumps({"schema_version": 1, "sequence": 1, "templates": list(entries.values()), "plugins": []}).encode()
    (root / "catalog.json").write_bytes(data)
    (root / "catalog.json.sig").write_bytes(maker.sign(data))
    return root, test_signer, entries


def test_all_overlays_survive_package_install_and_tampering_is_rejected(stage, tmp_path):
    root, key, entries = stage
    installed = tmp_path / "installed"
    for tid, entry in entries.items():
        path = download_template_and_verify(tid, str(root), installed, str(key))
        assert verify_installed_template(installed, tid, str(key))[0], tid
        source = HERE / tid / "sample"
        for fixture in source.rglob("*"):
            if fixture.is_file():
                assert (path.parent / "sample" / fixture.relative_to(source)).read_bytes() == fixture.read_bytes(), tid
        if tid not in SPECIALIZED:
            _, _, result = preview_sample(path.parent, entry, str(key))
            assert result["ok"] and not result["network_accessed"], (tid, result)
        else:
            with pytest.raises(ValueError, match="固定样本复验只支持"):
                preview_sample(path.parent, entry, str(key))
        sample_body = path.parent / "sample" / "body.txt"
        sample_body.write_bytes(sample_body.read_bytes() + b"\nchanged")
        assert not verify_installed_template(installed, tid, str(key))[0], tid
