from __future__ import annotations

import base64
import csv
import hashlib
import importlib.util
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pypdf import PdfWriter
from reportlab.pdfgen.canvas import Canvas


ROOT = Path(__file__).resolve().parents[1] / "plugins"
APD = ROOT / "academic-paper-downloader" / "0.9.2"
TIDE = ROOT / "tideprint-gate" / "0.4.2"
DOI = "10.3390/omni.123"


def load(path, key):
    spec = importlib.util.spec_from_file_location(key, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def apd(monkeypatch):
    monkeypatch.syspath_prepend(str(APD))
    return load(APD / "plugin.py", "candidate_academic")


def pdf(doi=DOI):
    buf = io.BytesIO()
    c = Canvas(buf, invariant=1)
    c.drawString(72, 720, "Title: Public fixture")
    c.drawString(72, 685, doi)
    c.showPage()
    c.save()
    return buf.getvalue()


def fixture_bytes(case):
    data = pdf("10.3390/other" if case == "wrong" else DOI)
    if case == "corrupt":
        return b"%PDF-1.7\ninvalid\n%%EOF"
    if case.startswith("encrypted"):
        out = io.BytesIO()
        w = PdfWriter(clone_from=io.BytesIO(data))
        w.encrypt("protected" if case == "encrypted_password" else "", "owner")
        w.write(out)
        return out.getvalue()
    return data


@pytest.mark.parametrize("case", ["correct", "wrong", "corrupt", "encrypted_password", "encrypted_blank"])
def test_current_pypdf_managed_identity_and_delivery(apd, tmp_path, monkeypatch, case):
    data = fixture_bytes(case)
    path = tmp_path / "fixture.pdf"
    path.write_bytes(data)
    assert apd._inspect_pdf(path) == apd._inspect_pdf(data)
    calls = []
    digest = hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(apd, "_host_save_pdf", lambda name, buf, maximum_bytes:
                        (calls.append(buf) or {"artifact_id": "sha256:" + digest, "sha256": digest}))
    record = apd._save_managed_pdf({"doi": DOI}, data, "synthetic")
    if case == "correct":
        assert record["verified"] is True and record["sha256"] == digest and calls == [data]
    else:
        assert record is None and calls == []


class LocalBroker:
    def __init__(self, fail_extension=None, records_fail=False):
        self.streams, self.files, self.states = {}, {}, {}
        self.fail_extension, self.records_fail = fail_extension, records_fail
        self.ops = []

    def call(self, op, query):
        self.ops.append(op)
        if op == "artifact.stream.open":
            name = query["name"]
            if self.fail_extension in (Path(name).suffix, "*"):
                raise ValueError("fixture collision")
            self.streams[name] = (query["media_type"], bytearray())
            return {"handle": name}
        if op == "artifact.stream.write":
            block = base64.b64decode(query["content_b64"], validate=True)
            self.streams[query["handle"]][1].extend(block)
            return {"written": len(block)}
        if op == "artifact.stream.abort":
            self.streams.pop(query["handle"], None)
            return {}
        if op == "artifact.stream.commit":
            name = query["handle"]
            mime, buf = self.streams.pop(name)
            self.files[name] = bytes(buf)
            digest = hashlib.sha256(buf).hexdigest()
            return {"name": name, "media_type": mime, "size": len(buf), "sha256": digest, "artifact_id": "sha256:" + digest}
        if op == "records.page":
            if self.records_fail:
                raise ValueError("fixture failure")
            return {"records": [{"data": {"report_source": "academic-paper-downloader", "doi": DOI, "title": "=Private",
                                          "artifact_id": "known", "verified": True}},
                                {"data": {"artifact_id": "foreign", "title": "DO NOT EXPORT"}}],
                    "next_cursor": None}
        if op == "privacy.redact":
            assert "title" in query["data"]
            return {"data": {**query["data"], "title": "=Masked"}}
        if op == "state.set":
            self.states[query["key"]] = query["value"]
            return {"saved": True}
        raise AssertionError(op)


@pytest.mark.parametrize(("extension", "read_error", "status"), [(None, False, "delivered"),
        (".csv", False, "partial"), ("*", False, "failed"), (None, True, "failed")])
def test_independent_report_receipts_and_safe_rows(extension, read_error, status):
    broker = LocalBroker(extension, read_error)
    module = load(APD / "lifecycle_reports.py", "candidate_reports")
    r = module.deliver(broker.call, "fixture-run", {"known"}, {"pdf_invalid": 1})
    assert r["status"] == status and r["report_generated"] is (status == "delivered")
    assert not broker.streams and r["receipt_in_state"]
    assert r["counts_complete"] is not read_error
    for ext, f in r["report_files"].items():
        if f["status"] == "delivered":
            raw = broker.files[f["name"]]
            assert hashlib.sha256(raw).hexdigest() == f["sha256"]
            assert b"Private" not in raw and b"DO NOT EXPORT" not in raw and b"=Masked" in raw
            if ext == "csv":
                assert list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))[1][1] == "'=Masked"
    if r["receipt_file"]["status"] == "delivered":
        assert json.loads(broker.files[r["receipt_file"]["name"]])["status"] == status


def test_no_implicit_remote_seed(apd, monkeypatch):
    monkeypatch.setattr(apd, "_sdk_active", lambda: True)
    monkeypatch.setattr(apd, "_sdk_call", lambda *args: pytest.fail("no broker contact before opt-in"))
    with pytest.raises(ValueError, match="source.seed_provider"):
        apd.handle("source.seed", {"config": {}})


def test_tideprint_first_304_vs_known_baseline(monkeypatch):
    obj = load(TIDE / "plugin.py", "candidate_tideprint")
    saved = {}
    def call(op, payload):
        if op == "state.get":
            return {"found": payload["key"] in saved, "value": saved.get(payload["key"])}
        assert op == "state.set"
        saved[payload["key"]] = payload["value"]
        return {"saved": True}
    monkeypatch.setitem(sys.modules, "omnicrawler_sdk", SimpleNamespace(call=call))
    assert set(obj.PLUGIN_METADATA["hook_events"]) == {"before_run", "before_fetch", "after_fetch", "after_run"}
    url = "https://example.test/item"
    def got(status):
        return obj.handle("hook.after_fetch", {"result": {"status": status, "url": url, "content_hash": "a"*64}})["persistent_change"]
    assert got(304)["status"] == "unassessed"
    assert got(304)["reason"] == "no_recorded_baseline" and not saved
    assert got(200)["status"] == "new"
    obj.handle("hook.after_run", {})
    obj.handle("hook.before_run", {})
    assert got(304)["status"] == "unchanged" and got(304)["revalidated"]
