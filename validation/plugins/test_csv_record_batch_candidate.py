"""CSV candidate adoption: handler/output contract; these tests do not launch a sandbox or publish a package."""
from __future__ import annotations

import base64
import hashlib
import runpy
from pathlib import Path

import pytest

ENTRY = (Path(__file__).resolve().parents[2] / "candidates/plugins/csv-to-records/1.0.4/plugin.py")
OFFER = {"version": 1, "dataset": "csv-rows"}
VALID = "sku,note\r\n001,one\r\n002,two\r\n001,one\r\n"
LEGACY = object()


@pytest.fixture(scope="module")
def handle():
    module = runpy.run_path(str(ENTRY))
    meta = module["PLUGIN_METADATA"]
    assert meta["record_batch_v1"] == ["csv-rows"] and meta["permissions"] == []
    return module["handle"]


def call(handle, text=VALID, *, offer=LEGACY, **options):
    result = {"final_url": "file:///synthetic/parts.csv", "body_b64": base64.b64encode(text.encode()).decode("ascii")}
    payload = {"result": result, "options": options}
    if offer is not LEGACY:
        payload["record_batch_offer"] = offer
    return handle("processor.process", payload)


def test_without_offer_remains_ordinary_processor_even_if_batch_key_set(handle):
    response = call(handle, batch_key="unknown")
    assert set(response) == {"records"}
    assert [r["data"]["sku"] for r in response["records"]] == ["001", "002", "001"]
    incomplete = call(handle, "sku,name\n001,one,extra\n", batch_key="sku")["records"]
    assert [r["record_type"] for r in incomplete] == ["csv_row", "csv_diagnostic"]


@pytest.mark.parametrize("offer", [None, {}, {"version": True, "dataset": "csv-rows"},
                                  {"version": 2, "dataset": "csv-rows"}, {"version": 1, "dataset": "other"},
                                  {"version": 1, "dataset": "csv-rows", "extra": 1}])
def test_invalid_explicit_offer_never_emits_a_normal_or_batch_success(handle, offer):
    with pytest.raises(ValueError, match="批次协议"):
        call(handle, offer=offer, batch_key="sku")


@pytest.mark.parametrize("options", [{}, {"batch_key": ""}, {"batch_key": " "}, {"batch_key": "absent"},
                                      {"batch_key": True}])
def test_offered_batch_never_guesses_the_key_column(handle, options):
    with pytest.raises(ValueError, match="batch_key"):
        call(handle, offer=OFFER, **options)


@pytest.mark.parametrize("text", ["sku,note\n ,x\n", "sku,note\n,missing\n", "sku,note\n" + "界" * 43 + ",x\n",
                                 'sku,note\n"line\nbreak",x\n', 'sku,note\n1,"unfinished\n2,lost\n',
                                 "sku,note\n1,wide,surplus\n", "sku,note\n1\n"])
def test_invalid_batch_rows_produce_neither_partial_rows_nor_diagnostics_as_data(handle, text):
    with pytest.raises(ValueError):
        call(handle, text, offer=OFFER, batch_key="sku")


def test_candidate_produces_only_inline_rows_with_literal_keys_and_no_self_deduplication(handle):
    assert call(handle, offer=OFFER, batch_key="sku") == {"record_batch": {**OFFER, "rows": [
        {"key": "001", "data": {"sku": "001", "note": "one"}},
        {"key": "002", "data": {"sku": "002", "note": "two"}},
        {"key": "001", "data": {"sku": "001", "note": "one"}},
    ]}}
    exact = call(handle, "sku,note\n A ,left\nA,right\n", offer=OFFER, batch_key="sku")
    assert [r["key"] for r in exact["record_batch"]["rows"]] == [" A ", "A"]
    assert call(handle, "sku,note\n", offer=OFFER, batch_key="sku") == {"record_batch": {**OFFER, "rows": []}}


def test_real_host_decodes_three_to_two_and_rejects_whole_conflicting_batch(handle):
    host = pytest.importorskip("omnicrawler.core.plugin_record_batch", reason="requires source host record_batch v1")
    from omnicrawler.core.models import CrawlRequest, FetchResult

    producer = host.BatchProducer("csv-to-records", "1.0.4", hashlib.sha256(ENTRY.read_bytes()).hexdigest(), ("csv-rows",))
    requested = CrawlRequest("file:///synthetic/parts.csv")
    def decode(text):
        result = FetchResult(requested, requested.url, 200, {"content-type": "text/csv"}, text.encode(), 0.0)
        return host.decode_batch(call(handle, text, offer=OFFER, batch_key="sku"), producer, "csv-rows", result, "r1")
    batch = decode(VALID)
    assert [r.data["sku"] for r in batch.records] == ["001", "002"]
    assert all(r.evidence["plugin_batch"]["entry_sha256"] == producer.entry_sha256
               and r.evidence["plugin_batch"]["run_id"] == "r1" for r in batch.records)
    assert len(set(batch.request.record_keys)) == 2
    with pytest.raises(ValueError, match="conflicting"):
        decode(VALID + "002,changed\r\n")
