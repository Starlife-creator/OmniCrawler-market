"""P10: run candidate plugin handlers on synthetic records; these are not sandbox/installation tests."""
from __future__ import annotations

import base64
import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CASES = json.loads((Path(__file__).parent / "fixtures" / "p10-delivery.json").read_text("utf-8"))
VERSIONS = {"csv-to-records": "1.0.4", "xml-to-records": "1.0.3", "record-merge": "1.1.1"}


def _run(name, body, *, options=None, operation="processor.process"):
    module = runpy.run_path(str(ROOT / "candidates" / "plugins" / name / VERSIONS[name] / "plugin.py"))
    assert module["PLUGIN_METADATA"]["version"] == VERSIONS[name]
    raw = body.encode("utf-8")
    response = {"final_url": "https://fixture.invalid/source", "body_b64": base64.b64encode(raw).decode("ascii")}
    return module["handle"](operation, {"result": response, "options": options or {}})["records"]


@pytest.mark.parametrize("delimiter", [",", ";", "\t"])
@pytest.mark.parametrize("explicit", [False, True])
def test_quoted_newline_and_escaped_quote_are_not_record_boundaries(delimiter, explicit):
    options = {"delimiter": delimiter} if explicit else {}
    raw = "\ufeff" + CASES["csv_valid"].replace(",", delimiter)
    rows = _run("csv-to-records", raw, options=options)
    assert [row["data"] for row in rows] == [{"id": "001", "notes": "alpha\r\nbeta"},
                                              {"id": "002", "notes": 'quoth "OK"'}]
    assert all(row["record_type"] == "csv_row" for row in rows)


@pytest.mark.parametrize("delimiter", [",", ";", "\t"])
@pytest.mark.parametrize("required", [False, True])
def test_unclosed_quote_does_not_merge_later_rows_or_return_a_partial_feed(delimiter, required):
    options = {"required_fields": ["id", "notes"]} if required else {}
    with pytest.raises(ValueError, match="CSV.*4"):
        _run("csv-to-records", CASES["csv_truncated"].replace(",", delimiter), options=options)


@pytest.mark.parametrize("operation", ["parser.process", "processor.process"])
@pytest.mark.parametrize("keep_namespace", [False, True])
def test_xml_namespaces_and_only_direct_parent_text(operation, keep_namespace):
    rows = _run("xml-to-records", CASES["xml"], operation=operation,
                options={"record_path": "r", "keep_namespace": keep_namespace})
    assert [row["data"] for row in rows] == [
        {"@{urn:a}id": "A", "@{urn:b}id": "B", "@id": "C", "#text": "x z!",
         "b": {"#text": "y tail", "i": "inner"}, "c": "child"},
        {"#text": "prefix", "b": "not parent"},
        {"b": "child only"},
    ]


def test_composite_merge_keeps_sources_types_and_the_actual_conflicting_value():
    rows = _run("record-merge", json.dumps({"batches": CASES["batches"]}),
                options={"key": ["left", "right"], "trust": ["preferred", "secondary"]})
    first, second, missing = rows
    assert first["record_type"] == second["record_type"] == "merged_record"
    a, b = first["data"], second["data"]
    assert (a["left"], a["right"]) == ("A|B", "C") and a["flag"] is True
    assert (b["left"], b["right"]) == ("A", "B|C") and b["flag"] is False
    assert a["_sources"] == b["_sources"] == ["preferred", "secondary"]
    conflicts = {c["field"]: c for c in a["_conflicts"]}
    assert set(conflicts) == {"flag", "detail"}  # 1 and 1.0 are the same JSON number.
    assert type(conflicts["flag"]["discarded"]) is int and conflicts["flag"]["discarded"] == 1
    assert type(conflicts["detail"]["discarded"]["x"][0]) is int and a["detail"]["x"][0] is False
    assert all(c["kept_from"] == "preferred" and c["from"] == "secondary" for c in conflicts.values())
    assert type(b["_conflicts"][0]["discarded"]) is int and b["_conflicts"][0]["discarded"] == 0
    assert missing["record_type"] == "keyless_record" and missing["data"]["source"] == "secondary"
