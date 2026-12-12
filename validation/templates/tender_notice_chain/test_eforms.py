"""Synthetic local XML. No TED access, publication or trust-key material."""

import hashlib
import json
import sys
from pathlib import Path

import eforms
import pytest
from defusedxml.common import DTDForbidden
from defusedxml.ElementTree import fromstring
from eforms import NS, adapt, main, observe
from omnicrawler.cli import main as host_cli
from omnicrawler.review.revision_projection import preview_revisions

HERE = Path(__file__).parent
BASE = (HERE / "baseline.xml").read_bytes()
CHANGE = (HERE / "change.xml").read_bytes()
PROCEDURE = "33333333-3333-4333-8333-333333333333"
KEY = [PROCEDURE, "LOT-0002"]


def chain(change=CHANGE):
    return adapt([("base", BASE), ("amended", change)])


def test_two_lots_reordered_only_declared_deadline_changes_and_every_xpath_reads_back():
    result = chain()
    assert result["skipped"] == []
    first, second = result["observations"]
    assert first["predecessor"] is None
    assert first["revision"] == second["predecessor"]["raw"]
    assert first["lots"]["LOT-0001"]["opening"]["date"] is None
    for obs, data in zip((first, second), (BASE, CHANGE), strict=True):
        root = fromstring(data)
        assert obs["evidence"]["sha256"] == hashlib.sha256(data).hexdigest()
        fields = [obs[k] for k in ("procedure", "notice", "version", "predecessor")]
        fields.extend(obs["changed_sections"])
        for lot in obs["lots"].values():
            fields.append(lot["id"])
            for name in ("deadline", "opening"):
                fields.extend((lot[name]["date"], lot[name]["time"]))
        for field in filter(None, fields):
            path = field["xpath"].removeprefix("/cn:ContractNotice/")
            assert [node.text for node in root.findall(path, NS)] == [field["raw"]]
    report = preview_revisions(json.loads(json.dumps(result["bundle"])))
    assert report["status"] == "ready_for_review"
    assert not report["source_bytes_verified"] and not report["published"]
    (change,) = report["changes"]
    assert (change["key"], change["field"]) == (KEY, "deadline")
    assert change["before"]["value"] == "2026-07-03T14:00:00+02:00"
    assert change["after"]["value"] == "2026-07-06T14:00:00+02:00"
    assert "Lot[2]/" in change["before"]["locator"] and "Lot[1]/" in change["after"]["locator"]
    opening = next(r for r in report["records"] if r["key"] == KEY)["fields"]["opening"]
    assert (opening["value"], opening["source"]) == ("2026-07-08T15:30:00+02:00", "base")


def test_nonstandard_prefix_and_opening_only_change():
    changed = CHANGE.replace(b"07-06", b"07-03").replace(b"15:30:00", b"16:30:00").replace(b"cbc", b"basic")
    (write,) = chain(changed)["bundle"]["revisions"][1]["writes"]
    assert write["values"] == {"opening": "2026-07-08T16:30:00+02:00"}


@pytest.mark.parametrize("replacement", [b"<cbc:EndTime>14:00:00</cbc:EndTime>", b""])
def test_missing_clock_or_its_zone_does_not_take_the_date_zone_or_write_null(replacement):
    result = chain(CHANGE.replace(b"<cbc:EndTime>14:00:00+02:00</cbc:EndTime>", replacement))
    event = result["observations"][1]["lots"]["LOT-0002"]["deadline"]
    assert event["value"] is None and event["date"]["raw"] == "2026-07-06+02:00"
    assert (event["time"]["raw"] if event["time"] else None) == ("14:00:00" if replacement else None)
    assert result["bundle"]["revisions"][1]["writes"] == []
    assert result["skipped"][0]["reason"] == "missing_date_time_or_zone"


def test_other_lot_change_is_not_authorized_by_the_section_list():
    result = chain(CHANGE.replace(b"2026-07-02", b"2026-07-04"))
    (skip,) = result["skipped"]
    assert (skip["key"][1], skip["reason"]) == ("LOT-0001", "lot_not_declared_changed")
    (write,) = result["bundle"]["revisions"][1]["writes"]
    assert write["key"] == KEY


@pytest.mark.parametrize(("old", "new", "reason"), [
    (b"111111111111-01", b"111111111111-02", "direct predecessors"),
    (b"333333333333", b"444444444444", "one procedure"),
    (b"LOT-0001", b"LOT-0002", "Duplicate lot"),
    (b"14:00:00+02:00", b"14:00:00+01:00", "Inconsistent"),
    (b"14:00:00+02:00", b"14:00:00+02:76", "Invalid date"),
    (b"</cbc:EndTime>", b"</cbc:EndTime><cbc:EndTime>12:00:00Z</cbc:EndTime>", "exactly one"),
    (b"<efac:Change>", b"<efbc:ChangedNoticeIdentifier>X</efbc:ChangedNoticeIdentifier><efac:Change>",
     "exactly one"),
    (b"notice-id-ref", b"other-ref", "Unexpected scheme"),
    (b">01</cbc:VersionID>", b">00</cbc:VersionID>", "positive notice version"),
])
def test_reject_ambiguous_or_invalid_input(old, new, reason):
    with pytest.raises(ValueError, match=reason):
        chain(CHANGE.replace(old, new))


def test_no_fake_base_or_consecutive_repeat():
    with pytest.raises(ValueError, match="direct predecessors"):
        adapt([("no baseline", CHANGE)])
    with pytest.raises(ValueError, match="unique revisions"):
        adapt([("base", BASE), ("amendment", CHANGE), ("same notice", CHANGE)])


def test_dtd_not_accepted():
    with pytest.raises(DTDForbidden):
        observe("test", BASE.replace(b"<ContractNotice ", b"<!DOCTYPE ContractNotice><ContractNotice "))


@pytest.mark.parametrize("zone", [b"Z", b"+00:00"])
def test_representing_same_instant_in_utc_is_not_a_change(zone):
    xml = CHANGE.replace(b"2026-07-06+02:00", b"2026-07-03" + zone).replace(
        b"14:00:00+02:00", b"12:00:00" + zone
    )
    result = chain(xml)
    assert result["skipped"] == []
    assert result["bundle"]["revisions"][1]["writes"] == []
    event = result["observations"][1]["lots"]["LOT-0002"]["deadline"]
    assert event["time"]["raw"] == "12:00:00" + zone.decode()


@pytest.mark.parametrize("literal", [b"2026-07-06", b"14:00:00"])
def test_unknown_offset_never_asserts_utc(literal):
    result = chain(CHANGE.replace(literal + b"+02:00", literal + b"-00:00"))
    assert result["bundle"]["revisions"][1]["writes"] == []
    assert result["skipped"][0]["reason"] == "missing_date_time_or_zone"


def test_read_limit_precedes_xml_parse(monkeypatch):
    monkeypatch.setattr(eforms, "_MAX_XML", 80)
    monkeypatch.setattr(sys, "argv", ["eforms", str(HERE / "baseline.xml")])
    with pytest.raises(ValueError, match="XML exceeds"):
        main()


def test_cli_host_bridge(monkeypatch, capsys, tmp_path):
    for flag in ([], ["--bundle-only"]):
        monkeypatch.setattr(sys, "argv", ["eforms", *flag, str(HERE / "baseline.xml"), str(HERE / "change.xml")])
        main()
        obj = json.loads(capsys.readouterr().out)
        if not flag:
            assert len(obj["observations"]) == 2
            obj = obj["bundle"]
        assert preview_revisions(obj)["changes"][0]["after"]["source"] == "change.xml"
    fixture = tmp_path / "revision.json"
    fixture.write_text(json.dumps(obj), encoding="utf-8")
    host_cli(["delivery", "revision-preview", str(fixture), "--materials", str(HERE / "materials.json")])
    report = json.loads(capsys.readouterr().out)
    assert report["source_bytes_verified"] and not report["published"]
    assert report["material_verification"]["verified_revisions"] == 2
    assert not report["material_verification"]["source_identity_authenticated"]
