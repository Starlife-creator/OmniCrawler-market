"""Unsigned XML candidate business contract; these are not sandbox/installation tests."""
from __future__ import annotations

import base64
import runpy
from pathlib import Path

import pytest

ENTRY = Path(__file__).resolve().parents[2] / "candidates/plugins/xml-to-records/1.0.4/plugin.py"
OFFER = {"version": 1, "dataset": "xml-rows"}
BODY = '<r xmlns:a="urn:a"><a:row id="001"><sku>ABC</sku></a:row><a:row id="1"><sku>BCD</sku></a:row></r>'


def call(op, text=BODY, *, offered=True, options=None, offer=None):
    payload = {"result": {"body_b64": base64.b64encode(text.encode()).decode(), "final_url": "file:///example.xml"},
               "options": {"record_path": "row", "record_key": "@id"} if options is None else options}
    if offered:
        payload["record_batch_offer"] = OFFER if offer is None else offer
    return runpy.run_path(str(ENTRY))["handle"](op, payload)


def test_exact_local_attributes_and_namespace_selectors():
    got = call("processor.process", options={"record_path": "{urn:a}row", "record_key": "@id"})
    assert list(got) == ["record_batch"] and got["record_batch"]["rows"] == [
        {"key": "001", "data": {"@id": "001", "sku": "ABC"}}, {"key": "1", "data": {"@id": "1", "sku": "BCD"}}]


@pytest.mark.parametrize("op", ["processor.process", "parser.process"])
def test_legacy_operations_do_not_project_without_offer(op):
    got = call(op, offered=False)
    assert list(got) == ["records"]
    assert [item["record_type"] for item in got["records"]] == ["xml_row", "xml_row"]


def test_parser_refuses_offer_even_when_it_is_valid_for_processor():
    with pytest.raises(ValueError, match="processor.process"):
        call("parser.process")


@pytest.mark.parametrize(("body", "options"), [
    (BODY, {"record_key": "@id"}), (BODY, {"record_path": "row"}), (BODY, {"record_path": "absent", "record_key": "@id"}),
    ('<r xmlns:n="urn:n"><n:row id="1"/><row id="2"/></r>', {"record_path": "row", "record_key": "@id"}),
    ('<r><row><sku> 001</sku></row></r>', {"record_path": "row", "record_key": "sku"}),
    ('<r><row id="001"/><row/></r>', {"record_path": "row", "record_key": "@id"}),
    ('<r><row>', {"record_path": "row", "record_key": "@id"}),
])
def test_invalid_selection_never_looks_like_empty_or_partial_success(body, options):
    with pytest.raises(ValueError):
        call("processor.process", body, options=options)


@pytest.mark.parametrize("offer", [{"version": True, "dataset": "xml-rows"}, {"version": 1, "dataset": "csv-rows"}])
def test_unknown_offer_rejects(offer):
    with pytest.raises(ValueError):
        call("processor.process", offer=offer)
