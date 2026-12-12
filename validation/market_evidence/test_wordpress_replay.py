"""The source package is signed; no receipt here is a signed performance claim."""

import json
import os
import socket
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import wordpress_replay as wp


@pytest.fixture(scope="module")
def observation():
    def fail_network(*_args, **_kwargs):
        pytest.fail("no DNS or network access during fixture replay")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket, "getaddrinfo", fail_network)
        patch.setattr(socket.socket, "connect", fail_network)
        return wp.observe(os.getenv("OMNI_EVIDENCE_HOST_COMMIT"))


def test_signed_json_fixture_never_upgrades_to_install_or_live(observation):
    facts = observation["observation"]
    assert facts["subject"]["id"] == wp.ENTRY
    assert facts["subject"]["version"] == "1.2.0"
    assert len(facts["subject"]["inputs_sha256"]) == 4
    assert facts["rows"]["expected"] == facts["rows"]["actual"] == 2
    assert facts["rows"]["expected_sha256"] == facts["rows"]["actual_sha256"]
    assert facts["checks"] == {
        "fixture_replay": "passed", "network_accessed": False, "installation": "not_run",
        "worker_smoke": "not_run", "business": "not_run", "live": "not_run",
    }
    host = facts["environment"]
    if os.getenv("OMNI_EVIDENCE_HOST_COMMIT"):
        assert host["host_state"] == "archive_verified"
        assert host["host_commit"] == os.environ["OMNI_EVIDENCE_HOST_COMMIT"]
    elif host["host_state"] != "clean":
        assert host["host_commit"] is None
    wire = json.dumps(observation)
    assert all(x not in wire for x in (str(wp.SOURCE), str(wp.MARKET), "://", "example.test", "content_html"))
    assert wp._compare(json.loads(wire), observation) == {
        "local_fixture_reproduced": True, "receipt_signature": "unsigned", "trusted_badge": False,
    }


@pytest.mark.parametrize(("area", "key", "value"), [
    ("subject", "id", "tender_notice_chain"),
    ("subject", "version", "99.9.9"),
    ("subject", "package_manifest_sha256", "a" * 64),
    ("environment", "host_commit", "f" * 40),
    ("environment", "machine", "never-tested"),
    ("environment", "lock_sha256", "1" * 64),
    ("scenario", "provider", "unrelated-plugin"),
    ("rows", "expected", 0),
    ("checks", "fixture_replay", "failed"),
    ("checks", "network_accessed", 0),
    ("checks", "live", "passed"),
])
def test_recomputed_digest_does_not_authorize_different_scope(observation, area, key, value):
    claim = deepcopy(observation)
    claim["observation"][area][key] = value
    claim["sha256"] = wp._sha(wp._canonical(claim["observation"]))
    with pytest.raises(ValueError, match="not_reproduced"):
        wp._compare(claim, observation)


def test_unsigned_claim_does_not_accept_badge_or_signature(observation):
    for field, value in (("trusted_badge", True), ("trusted_badge", 0), ("receipt_signature", "verified")):
        with pytest.raises(ValueError, match="untrusted_envelope"):
            wp._compare({**observation, field: value}, observation)
    with pytest.raises(ValueError, match="digest_mismatch"):
        wp._compare({**observation, "sha256": "0" * 64}, observation)


def test_missing_denominator_or_expired_result_cannot_replay(observation):
    claim = deepcopy(observation)
    del claim["observation"]["rows"]["expected"]
    claim["sha256"] = wp._sha(wp._canonical(claim["observation"]))
    with pytest.raises(ValueError, match="not_reproduced"):
        wp._compare(claim, observation)
    for days in (-91, 1):
        claim = deepcopy(observation)
        claim["observation"]["checked_at"] = (datetime.now(UTC) + timedelta(days=days)).isoformat()
        claim["sha256"] = wp._sha(wp._canonical(claim["observation"]))
        with pytest.raises(ValueError, match="expired_or_future"):
            wp._compare(claim, observation)


def test_missing_sample_or_wrong_sample_pin_rejected_without_editing_a_package(monkeypatch):
    _, _, folder, pins = wp._package(wp.ENTRY)
    assert wp._inputs(folder, pins)
    name = "sample/body.txt"
    with pytest.raises(ValueError, match="changed_input"):
        wp._inputs(folder, {**pins, name: "sha256:" + "0" * 64})
    exists = Path.is_file
    monkeypatch.setattr(Path, "is_file", lambda path: path != folder / name and exists(path))
    with pytest.raises(ValueError, match="missing_signed_input"):
        wp._inputs(folder, pins)


def test_local_eforms_adapter_has_no_signed_catalog_entry():
    assert (wp.MARKET / "validation/templates/tender_notice_chain/eforms.py").is_file()
    with pytest.raises(ValueError, match="no_unique_signed_template"):
        wp._package("tender_notice_chain")


def test_matching_failed_observations_do_not_count_as_success(observation):
    failed = deepcopy(observation)
    failed["observation"]["checks"]["fixture_replay"] = "failed"
    failed["sha256"] = wp._sha(wp._canonical(failed["observation"]))
    with pytest.raises(ValueError, match="not_reproduced"):
        wp._compare(failed, failed)



def test_install_only_cannot_be_relabelled_as_replay(observation):
    claim = deepcopy(observation)
    claim["observation"]["checks"].update(installation="passed", fixture_replay="not_run")
    claim["sha256"] = wp._sha(wp._canonical(claim["observation"]))
    with pytest.raises(ValueError, match="not_reproduced"):
        wp._compare(claim, claim)


def test_untracked_host_file_blocks_head_attribution(monkeypatch):
    monkeypatch.setattr(wp, "HOST", wp.SOURCE)
    origin = {**wp.provenance(wp.CATALOG), "host_tracked_dirty": False, "host_commit": "1" * 40}
    monkeypatch.setattr(wp, "provenance", lambda *_: origin)
    monkeypatch.setattr(wp, "_git", lambda *_: "?? src/omnicrawler/extra.py")
    env = wp._environment(None)
    assert env["host_state"] == "dirty"
    assert env["host_commit"] is None


@pytest.mark.skipif(not os.getenv("OMNI_EVIDENCE_HOST_COMMIT"), reason="requires Git archive baseline")
def test_pinned_archive_rejects_one_changed_host_byte(monkeypatch):
    original = Path.read_bytes
    target = wp.SOURCE / "src/omnicrawler/__init__.py"

    def changed(path):
        data = original(path)
        if path == target:
            return data + b" "
        return data

    monkeypatch.setattr(Path, "read_bytes", changed)
    with pytest.raises(ValueError, match="archive_bytes_differ"):
        wp._verify_archive(wp.SOURCE, os.environ["OMNI_EVIDENCE_HOST_COMMIT"])
