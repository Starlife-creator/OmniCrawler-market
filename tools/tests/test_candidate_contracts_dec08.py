"""Offline business contracts for the unsigned December candidate sources.

These tests load local Python source as units. They do NOT substitute for a
signature check or successful execution through the production worker.
"""
from __future__ import annotations

import base64
import csv
import hmac
import importlib.util
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2] / "candidates" / "plugins"
VERSIONS = {name: "1.0.1" for name in (
    "har-extract", "json-schema-lite", "natural-sort", "retry-budget",
    "sitemap-splitter", "text-chunk", "text-stats", "url-rules",
)}
VERSIONS.update({name: "1.1.1" for name in ("field-alias", "csv-io", "diff-report", "text-similarity", "notify-webhook")})
VERSIONS["mask-sensitive"] = "1.2.1"
VERSIONS["validate-items"] = "1.2.1"
URL = "https://fixture.invalid/input"


def entry(name):
    path = ROOT / name / VERSIONS[name] / "plugin.py"
    spec = importlib.util.spec_from_file_location(f"candidate_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def response(value, **options):
    body = value if isinstance(value, bytes) else json.dumps(value).encode()
    return {"result": {"body_b64": base64.b64encode(body).decode(), "final_url": URL}, "options": options}


def run(name, value, *, operation="processor.process", **options):
    result = entry(name).handle(operation, response(value, **options))
    assert not result.get("requests")
    assert all(row["source_url"] == URL for row in result["records"])
    return [r["data"] for r in result["records"]]


@pytest.mark.parametrize("keep", [True, False])
def test_alias_evidence_survives_single_conflict_and_no_input_mutation(keep):
    plugin = entry("field-alias")
    rows = [{"name": "kept", "label": "other"}, {"name": 0, "label": False},
            {"name": {"a": 1, "b": 2}, "label": {"b": 2, "a": 1}}, {"label": "fresh"}, {}]
    original = json.loads(json.dumps(rows))
    options = {"aliases": {"name": ["label"]}, "drop_source": not keep}
    batch = plugin.handle("processor.alias", {"items": rows, "config": options})
    assert [c["index"] for c in batch["conflicts"]] == [0, 1]
    for i, row in enumerate(rows):
        ret = plugin.handle("transformer.transform", {
            "record": {"data": row, "source_url": URL, "evidence": {"original": True}}, "options": options,
        })
        if i < 2:
            assert ret["record"]["evidence"]["original"]
            assert ret["record"]["evidence"]["_field_alias_conflicts"][0]["values"] == row
            assert ret["record"]["source_url"] == URL
        result = ret.get("record", ret)["data"]
        assert result == batch["items"][i]
        if "label" in row:
            assert ("label" in result) == keep
    assert rows == original


def test_mask_zero_hmac_and_metadata_never_disclose():
    plugin = entry("mask-sensitive")
    address = "sample.person@example.invalid"
    untouched = "13800123456"
    row = {"email": address, "nested": {"sku_token": address}, "sku": untouched}
    for op in ("processor.mask", "hook.before_export"):
        out = plugin.handle(op, {"items": [row], "config": {"keep": 0}})
        assert address not in json.dumps(out) and "sam" not in json.dumps(out)
        assert out["items"][0] == {"email": "*" * len(address), "nested": {"sku_token": "*" * len(address)}, "sku": untouched}
    options = {"engine": "standalone", "keep": 0}
    rec = plugin.handle("transformer.transform", {"record": {"data": row, "evidence": {"email": address}}, "options": options})
    assert rec["record"]["evidence"]["email"] == "*" * len(address)
    assert run("mask-sensitive", [row], **options)[0] == rec["record"]["data"]
    out = plugin.handle("processor.mask", {"items": [{"email": address}], "config": {"secret": "unit-test-key"}})
    expected = "h:" + hmac.digest(b"unit-test-key", address.encode(), "sha256").hex()[:16]
    assert out["items"][0]["email"] == expected and not out["reversible"]


@pytest.mark.parametrize("bad", [-1, 11, "bogus", False, 0.2])
def test_mask_does_not_silently_weaken_invalid_keep(bad):
    for op in ("processor.mask", "hook.before_export"):
        with pytest.raises(ValueError, match="keep"):
            entry("mask-sensitive").handle(op, {"items": [{"email": "synthetic"}], "config": {"keep": bad}})


def test_sort_is_stable_in_both_directions_and_does_not_claim_transformer():
    source = [{"title": x} for x in ("v01", "v1", "v10", "v2")]
    assert [x["title"] for x in run("natural-sort", source)] == ["v01", "v1", "v2", "v10"]
    assert [x["title"] for x in run("natural-sort", source, reverse=True)] == ["v10", "v2", "v01", "v1"]
    assert entry("natural-sort").PLUGIN_METADATA["plugin_types"] == ["processor"]


def test_paired_comparisons_fail_closed_on_missing_side():
    diff = run("diff-report", {"previous": [{"key": "x"}], "current": [{"key": "x", "n": None}]})[0]
    assert diff["changed"] == [{"key": "x", "fields": ["n"]}]
    with pytest.raises(ValueError): run("diff-report", {"current": []})
    with pytest.raises(ValueError, match="重复"): run("diff-report", {"previous": [], "current": [{"key":"x"}]*2})
    assert run("text-similarity", {"before": "abc", "after": "abc"})[0]["ratio"] == 1
    with pytest.raises(ValueError): run("text-similarity", {"before":"abc"})


@pytest.mark.parametrize("op", ["processor.process", "parser.process"])
def test_offline_har_metadata_and_sitemap_record_kind(op):
    sample = {"log": {"entries": [{"_resourceType":"xhr", "request":{"url": "https://fixture.invalid/private",
               "method":"GET"}, "response":{"status":200,"content":{"text":"private sample"}}}]}}
    rows = run("har-extract", sample, operation=op)
    assert rows == [{"method":"GET","status":200,"resource_type":"xhr","time_ms":None}]
    assert "private" not in json.dumps(rows)
    for root, node, kind in [("urlset","url","sitemap_page"), ("sitemapindex","sitemap","child_sitemap")]:
        xml = f"<{root}><{node}><loc>page</loc></{node}></{root}>".encode()
        ret = entry("sitemap-splitter").handle(op, response(xml))
        assert not ret.get("requests")
        assert [(r["record_type"],r["data"]["loc"]) for r in ret["records"]] == [(kind, "https://fixture.invalid/page")]


def test_schema_chunk_retry_and_row_transforms():
    schema = {"type":"object", "required":["name"]}
    rows = run("json-schema-lite", [{"id":1}, {"name": "A"}], schema=schema)
    assert rows[0]["id"] == 1 and rows[0]["_schema_errors"] and rows[1] == {"name":"A"}
    with pytest.raises(ValueError): run("json-schema-lite", [])
    data = run("text-chunk", [{"book":"x","text":"short sentence."}])
    assert data == [{"book":"x","text":"short sentence.","_chunk_index":0,"_chunk_start":0,"_chunk_end":15}]
    assert run("retry-budget", {"attempt":1,"status":429,"retry_after":7}, jitter=0)[0]["delay_seconds"] == 7
    assert not run("retry-budget", {"attempt":1,"status":403})[0]["retry"]
    out = entry("text-stats").handle("transformer.transform", {"record":{"data":{"text":"中英 abc","sku":"0001"}}})["data"]
    assert out["_text_stats"]["words"] == 3 and out["sku"] == "0001"
    rule = {"kind":"prefix","match":"/old","replace":"/new"}
    for raw, expected in [("/old/a","/new/a"),("/keep","/keep")]:
        data = entry("url-rules").handle("transformer.transform", {"record":{"data":{"url":raw}}, "options":{"rules":[rule]}})["data"]
        assert data == {"url":expected}
    assert entry("url-rules").handle("transformer.transform", {"record":{"data":{"id":1}}}) == {"data":{"id":1}}


def test_csv_rejects_ambiguous_headers_and_rows_before_export(monkeypatch):
    assert run("csv-io", b'code,text\r\n0001,"on\ntwo"') == [{"code":"0001","text":"on\ntwo"}]
    for row in (b"x,x\na,b", b"x,y\none", b"x,y\none,two,three"):
        with pytest.raises(ValueError): run("csv-io", row)
    state = {"data": bytearray(), "ops":[], "write_fails":False}
    def call(operation, payload):
        state["ops"].append(operation)
        if operation == "records.page":
            if "cursor" not in payload: return {"records":[{"data":{"id":"0007","text":"=x"}}],"next_cursor":"second"}
            assert payload["cursor"] == "second"
            return {"records":[{"data":{"id":"0008","text":"two"}}],"next_cursor":None}
        if operation == "artifact.stream.open": return {"handle":"test"}
        assert payload["handle"] == "test"
        if operation == "artifact.stream.write":
            if state["write_fails"]: raise ValueError("injected write failure")
            state["data"].extend(base64.b64decode(payload["content_b64"]))
        return {"name":"records.csv"}
    monkeypatch.setitem(sys.modules, "omnicrawler_sdk", SimpleNamespace(call=call))
    plug = entry("csv-io")
    assert plug.handle("exporter.export", {"run_id":"sample"})["count"] == 2
    assert list(csv.DictReader(io.StringIO(state["data"].decode("utf-8-sig")))) == [
        {"id":"0007","text":"'=x"},{"id":"0008","text":"two"}]
    state.update(write_fails=True,ops=[])
    with pytest.raises(ValueError, match="injected"): plug.handle("exporter.export", {"run_id":"sample"})
    assert state["ops"][-1] == "artifact.stream.abort" and "artifact.stream.commit" not in state["ops"]


@pytest.mark.parametrize("name", sorted(VERSIONS))
def test_candidates_do_not_treat_unknown_operation_as_success(name):
    assert entry(name).handle("unknown.operation", {}) == {"operation": "unknown.operation"}


def test_notification_is_local_preview_never_a_delivery_receipt():
    event = {"task_id":"demo", "status":"succeeded", "succeeded":2, "url":"https://fixture.invalid/no-send"}
    rows = run("notify-webhook", event)
    assert rows[0]["delivery_status"] == "preview_only" and rows[0]["summary"]["succeeded"] == 2
    assert "no-send" not in json.dumps(rows)
    assert run("notify-webhook", {**event, "status":"queued"}) == []
    with pytest.raises(ValueError): run("notify-webhook", {**event,"status":"not-a-state"})
    mod = entry("notify-webhook")
    assert mod.PLUGIN_METADATA["permissions"] == [] and mod.PLUGIN_METADATA["plugin_types"] == ["processor"]

@pytest.mark.parametrize(("status", "canonical"), [
    ("partial_success", "partial_success"), ("completed_with_errors", "partial_success"),
    ("interrupted", "cancelled"), ("paused", None), ("retrying", None),
])
def test_notification_normalizes_native_terminal_states(status, canonical):
    rows = run("notify-webhook", {"task_id": "fixture", "status": status})
    assert [r["summary"]["status"] for r in rows] == ([canonical] if canonical else [])


def test_validation_uses_full_counts_and_bounded_anonymous_details():
    rows = [{"key": f"private-{i % 110}", "title": "", "html": "<html>"} for i in range(240)]
    report = run("validate-items", rows, required=["title"], fail_on=["duplicates"])[0]
    assert report["counts"] == {"missing": 240, "suspicious": 240, "duplicates": 110}
    assert report["total"] == 240 and report["fatal"] and not report["ok"] and report["details_truncated"]
    assert len(report["missing"]) == len(report["suspicious"]) == 100
    assert "private-" not in json.dumps(report)
    good = run("validate-items", [{"key": "ok", "n": 0, "f": False}], required=["n", "f"])[0]
    assert good["ok"] and not good["fatal"]
    assert entry("validate-items").PLUGIN_METADATA["hook_events"] == ["before_export"]


@pytest.mark.parametrize("invalid", [{"fail_on": ["duplicats"]}, {"required": "title"},
                                      {"max_field_chars": 0}, {"key_field": False}])
def test_validation_rejects_false_green_configuration(invalid):
    with pytest.raises(ValueError):
        run("validate-items", [{"key": "ok", "title": "x"}], **invalid)

@pytest.mark.parametrize("invalid", ["['misnamed']", "[]", "['before_export','before_export']"])
def test_market_draft_rejects_bad_hook_subscriptions(tmp_path, invalid):
    from tools.validate_submission import _validate_plugin_payload
    original = (ROOT / "validate-items" / "1.2.1" / "plugin.py").read_text(encoding="utf-8")
    changed = original.replace('"hook_events": ["before_export"]', f'"hook_events": {invalid}')
    (tmp_path / "plugin.py").write_text(changed, encoding="utf-8")
    with pytest.raises(ValueError, match="hook_events"):
        _validate_plugin_payload(tmp_path, "validate-items", "1.2.1")
