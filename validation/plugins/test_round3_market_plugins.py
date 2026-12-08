"""Local offline regressions for four market plugins; exercise real namespaced handle contracts."""
from __future__ import annotations

import base64
import importlib.util
import json
import re
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
CASES = json.loads((Path(__file__).parent / "fixtures/round3-market-plugins.json").read_text("utf-8"))
FUNCTIONAL = ("date-normalizer", "microdata-to-records", "json-schema-lite", "text-chunk")
COPIES = {
    **dict.fromkeys(("har-extract", "natural-sort", "retry-budget", "sitemap-splitter", "text-stats", "url-rules"), "1.0.2"),
    **dict.fromkeys(("csv-io", "diff-report", "field-alias", "notify-webhook", "text-similarity"), "1.1.2"),
    "mask-sensitive": "1.2.2", "validate-items": "1.2.2", "tideprint-gate": "0.4.3",
}


def _handler(name):
    path = ROOT / "candidates/plugins" / name / "1.0.2/plugin.py"
    spec = importlib.util.spec_from_file_location("fixture_" + name.replace("-", "_"), path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.handle


def _body(raw: bytes, options: dict):
    return {
        "result": {"final_url": CASES["source_url"], "body_b64": base64.b64encode(raw).decode("ascii")},
        "options": options,
    }


def _json_body(rows, **options):
    return _body(json.dumps(rows, ensure_ascii=False).encode("utf-8"), options)


def _date(value, **options):
    payload = {"record": {"data": {"date": value, "untouched": "keep"}}, "options": options}
    return _handler("date-normalizer")("transformer.transform", payload)["data"]


@pytest.mark.parametrize("zone,suffix", CASES["dates"]["valid"].items())
def test_explicit_timezone(zone, suffix):
    data = _date(CASES["dates"]["input"], assume_tz=zone)
    assert data["date_iso"] == CASES["dates"]["input"] + "T00:00:00" + suffix
    assert data["untouched"] == "keep"


@pytest.mark.parametrize("zone", CASES["dates"]["invalid"])
def test_bad_timezone_is_a_configuration_error(zone):
    with pytest.raises(ValueError, match="assume_tz"):
        _date(CASES["dates"]["input"], assume_tz=zone)


def test_missing_and_invalid_input_zone_are_distinct():
    value = CASES["dates"]["input"]
    assert _date(value)["date_iso"].endswith("+08:00")
    assert _date(value + "T12:00:00-06:00", assume_tz="UTC")["date_iso"].endswith("-06:00")
    data = _date(CASES["dates"]["bad_data"])
    assert data["date_iso"] is None and data["_date_unparsed_reason"]


@pytest.mark.parametrize("operation", ["parser.process", "processor.process"])
def test_nested_inert_subtrees_cannot_create_or_change_entities(operation):
    sample = CASES["microdata"]
    out = _handler("microdata-to-records")(operation, _body(sample["html"].encode("utf-8"), {}))
    assert [r["data"] for r in out["records"]] == sample["expected"]
    assert all(r["source_url"] == CASES["source_url"] for r in out["records"])
    assert out["items"] == 2 and not out["problems"]


def test_schema_enum_uses_json_types_at_all_depths():
    sample = CASES["schema"]
    out = _handler("json-schema-lite")("processor.process", _json_body(sample["rows"], schema=sample["schema"]))
    assert [r["data"].get("_schema_errors", []) and
            [e["path"] for e in r["data"]["_schema_errors"]] for r in out["records"]] == sample["errors"]
    assert all({k: v for k, v in r["data"].items() if k != "_schema_errors"} == row
               for row, r in zip(sample["rows"], out["records"], strict=True))


@pytest.mark.parametrize("schema,needle", [
    ({"properties": {"not/in~data": {"type": "integar"}}}, "/properties/not~1in~0data/type"),
    ({"type": ["number", "null"]}, "/type"),
    ({"properties": []}, "/properties"),
    ({"items": False}, "/items"),
    ({"type": "object", "required": "id"}, "/required"),
    ({"enum": 1}, "/enum"),
    ({"enum": []}, "/enum"),
    ({"minLength": True}, "/minLength"),
    ({"minimum": False}, "/minimum"),
    ({"properties": {"field": {"pattern": "["}}}, "/properties/field/pattern"),
])
def test_invalid_schema_is_rejected_even_on_empty_input(schema, needle):
    run = _handler("json-schema-lite")
    with pytest.raises(ValueError, match=re.escape(needle)):
        run("processor.process", _json_body([], schema=schema))
    with pytest.raises(ValueError, match=re.escape(needle)):
        run("validate", {"records": [], "schema": schema})


def test_supported_annotations_and_unknown_keys_preserve_contracts():
    run = _handler("json-schema-lite")
    assert len(run("processor.process", _json_body([{"a": 1}], schema={"title": "A"}))["records"]) == 1
    with pytest.raises(ValueError):
        run("processor.process", _json_body([{}], schema={"some-unknown-key": 1}))
    assert run("validate", {"records": [{}], "schema": {"some-unknown-key": 1}})["unsupported_keywords"]


@pytest.mark.parametrize("text", CASES["markdown"]["texts"])
def test_markdown_overlap_offsets_progress_and_never_split_code(text):
    sample = CASES["markdown"]
    run = _handler("text-chunk")
    rows = [r["data"] for r in run("processor.process", _json_body(
        [{"text": text, "keep": 9}], size=sample["size"], overlap=sample["overlap"]))["records"]]
    fence = chr(96) * 3
    markers = [m.start() for m in re.finditer(re.escape(fence), text)]
    pairs = [(markers[i], markers[i + 1] + 3 if i + 1 < len(markers) else len(text))
             for i in range(0, len(markers), 2)]
    last_start, last_end = -1, 0
    for index, row in enumerate(rows):
        start, end = row["_chunk_start"], row["_chunk_end"]
        assert last_start < start <= last_end < end
        assert all(not a < start < b and not a < end < b for a, b in pairs)
        assert row["text"] == text[start:end] and row["keep"] == 9 and row["_chunk_index"] == index
        last_start, last_end = start, end
    assert last_end == len(text)
    if not markers:
        assert len(rows) > 1 and rows[1]["_chunk_start"] < rows[0]["_chunk_end"]


@pytest.mark.parametrize("name,version", {**dict.fromkeys(FUNCTIONAL, "1.0.2"), **COPIES}.items())
def test_updated_listings_identify_version_not_transient_publication_state(name, version):
    directory = ROOT / "candidates/plugins" / name / version
    meta = yaml.safe_load((directory / "plugin.yaml").read_text("utf-8"))
    assert meta["id"] == name and meta["version"] == version
    for fn in ("listing.md", "README.md"):
        path = directory / fn
        if fn == "README.md" and not path.exists():
            continue
        text = path.read_text("utf-8")
        assert version in text
        assert not any(token in text for token in ("尚未签名", "未签名源码候选", "未签名候选", "此候选未发布"))
