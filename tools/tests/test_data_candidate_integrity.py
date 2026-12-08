"""Synthetic contract tests for unsigned candidate payloads, not worker/signer acceptance."""
import base64
import hashlib
import importlib.util
import json
import sqlite3
import sys
import types
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

CANDIDATES = Path(__file__).resolve().parents[2] / "candidates" / "plugins"
SOURCE = "https://example.invalid/fixture"


def candidate(name, version):
    path = CANDIDATES / name / version / "plugin.py"
    spec = importlib.util.spec_from_file_location("testdata_" + name.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def process(plugin, body, options=None, op="processor.process"):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    output = plugin.handle(op, {"result": {"final_url": SOURCE, "body_b64": base64.b64encode(raw).decode()},
                                "options": options or {}})
    assert all(row["source_url"] == SOURCE for row in output["records"])
    return [row["data"] for row in output["records"]]


def test_tsv_uses_logical_rows_not_physical_lines():
    plugin = candidate("csv-to-records", "1.0.3")
    raw = 'id\tname\r\n001\t"Tidal, Atlas\n第二行"\r\n002\tRiver\r\n'.encode("utf-8-sig")
    rows = [{"id": "001", "name": "Tidal, Atlas\n第二行"}, {"id": "002", "name": "River"}]
    assert process(plugin, raw) == rows == process(plugin, raw, {"delimiter": "\t"})
    assert process(plugin, b'id;name\n1;"a,b"\n2;b\n')[0]["name"] == "a,b"
    with pytest.raises(ValueError, match="重复"):
        process(plugin, b"id,id\n1,2\n")
    ragged = process(plugin, b"id,name\n1,X,Y\n2,Z\n", {"delimiter": ","})
    assert ragged[:2] == [{"id": "1", "name": "X", "col_extra_1": "Y"}, {"id": "2", "name": "Z"}]
    assert ragged[-1]["problems"][0]["actual"] == 3


def test_merge_key_field_boundaries_and_real_provenance():
    plugin = candidate("record-merge", "1.1.0")
    data = {"batches": [
        {"source": "A", "records": [{"a": "a|b", "b": "c"}, {"a": "a", "b": "b|c"}, {"note": "keyless"}]},
        {"source": "B", "records": [{"a": "a|b", "b": "c", "price": 0}]},
        {"source": "C", "records": [{"a": "a|b", "b": "c", "price": 2}]},
    ]}
    opts = {"key": ["a", "b"], "trust": ["A", "B", "C"]}
    rows = process(plugin, data, opts)
    assert [(r.get("a"), r.get("b")) for r in rows[:2]] == [("a|b", "c"), ("a", "b|c")]
    assert rows[0]["price"] == 0 and rows[0]["_conflicts"] == [
        {"field": "price", "kept_from": "B", "discarded": 2, "from": "C"}]
    assert rows[2] == {"source": "A", "record": {"note": "keyless"}}
    direct = plugin.handle("merge", {**opts, **data})
    assert direct["conflicts"][0]["key"] == ["a|b", "c"]
    with pytest.raises(ValueError, match="options.key"):
        process(plugin, data)


@pytest.mark.parametrize("op", ["parser.process", "processor.process"])
def test_xml_attribute_collision_preserves_names_and_values(op):
    plugin = candidate("xml-to-records", "1.0.2")
    doc = '<r xmlns:x="urn:a" xmlns:y="urn:b"><n %s unit="kg">2</n></r>'
    for order in ['id="0" x:id="A" y:id="B"', 'y:id="B" x:id="A" id="0"']:
        actual = process(plugin, (doc % order).encode(), {"record_path": "n"}, op)
        assert actual == [{"@id": "0", "@{urn:a}id": "A", "@{urn:b}id": "B", "@unit": "kg", "#text": "2"}]
    lone = b'<n xmlns:x="urn:a" x:id="A"/>'
    assert process(plugin, lone, {}, op)[0]["@id"] == "A"
    assert process(plugin, lone, {"keep_namespace": True}, op)[0]["@{urn:a}id"] == "A"


@pytest.mark.parametrize("v", [float("nan"), float("inf"), -float("inf")])
def test_jsonl_rejects_nonfinite_even_nested(v):
    plugin = candidate("export-jsonl", "1.2.0")
    with pytest.raises(ValueError):
        plugin.handle("exporter.jsonl", {"items": [{"id": 1}, {"v": [v]}]})
    assert plugin.to_jsonl([{"id": 0}])["text"] == '{"id":0}\n'


def test_jsonl_actual_broker_paging_abort_readback(tmp_path, monkeypatch):
    # The market-only CI need not install the host; the paired-repository gate
    # must include host/src on PYTHONPATH for this real SQLite/broker test.
    broker_cls = pytest.importorskip("omnicrawler.plugins.plugin_broker").CapabilityBroker
    from omnicrawler.plugins.plugin_broker_contracts import CapabilityError
    plugin = candidate("export-jsonl", "1.2.0")
    db = sqlite3.connect(tmp_path / "records.sqlite")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE records (run_id TEXT, record_id TEXT, source_url TEXT, data_json TEXT)")
    db.executemany("INSERT INTO records VALUES (?,?,?,?)", [
        ("run", str(i), SOURCE, json.dumps({"id": str(i).zfill(3), "v": "中文"}, ensure_ascii=False))
        for i in range(205)])
    db.execute("INSERT INTO records VALUES ('other','secret','other','{}')")
    state = types.SimpleNamespace(rows=lambda sql, params: db.execute(sql, params))
    broker = broker_cls(permissions=set(plugin.PLUGIN_METADATA["permissions"]), system_info={},
                        state_store=state, run_id="run", artifact_root=tmp_path)
    sdk = types.ModuleType("omnicrawler_sdk")
    sdk.call = broker.dispatch
    monkeypatch.setitem(sys.modules, "omnicrawler_sdk", sdk)
    try:
        good = plugin.handle("exporter.export", {"options": {"name": "good.jsonl"}})
        content = (tmp_path / "good.jsonl").read_bytes()
        assert good["count"] == 205 and good["artifact"]["sha256"] == hashlib.sha256(content).hexdigest()
        assert broker.op_counts["records.page"] == 3
        assert [json.loads(line)["id"] for line in content.splitlines()] == [str(i).zfill(3) for i in range(205)]
        with pytest.raises(CapabilityError):
            plugin.handle("exporter.export", {"options": {"name": "good.jsonl"}})
        db.execute("""INSERT INTO records VALUES ('run','bad','bad','{"v":NaN}')""")
        with pytest.raises(ValueError):
            plugin.handle("exporter.export", {"options": {"name": "bad.jsonl"}})
        assert not (tmp_path / "bad.jsonl").exists() and not list(tmp_path.glob("*.part"))
        assert (tmp_path / "good.jsonl").read_bytes() == content
    finally:
        broker.close()
        db.close()


def test_feed_invalid_optional_dates_are_not_fabricated_and_body_survives():
    plugin = candidate("feed-builder", "1.0.2")
    article = {"id": "A", "url": SOURCE, "title": "A & B", "content_html": "<p>body</p>",
               "published_at": "bad-date", "modified_at": "2026-12-01T12:30:00+08:00"}
    opts = {"format": "json", "channel": {"title": "Feed"}}
    report, = process(plugin, [article], opts)
    item, = json.loads(report["content"])["items"]
    assert item["url"] == SOURCE and item["content_html"] == "<p>body</p>"
    assert item["date_modified"] == "2026-12-01T04:30:00Z" and "date_published" not in item
    assert report["warnings"] and not report["problems"]
    article["published_gmt"] = "2026-11-30T11:12:13.125"
    fresh, = process(plugin, [article], opts)
    assert json.loads(fresh["content"])["items"][0]["date_published"] == "2026-11-30T11:12:13.125000Z"
    assert not fresh["warnings"]
    del article["published_gmt"]
    article["published_at"] = "2026-11-30T11:12:13"
    result, = process(plugin, [article], opts)
    assert "date_published" not in json.loads(result["content"])["items"][0]


def test_feed_rss_and_atom_validate_time_without_silent_clock_fallback():
    plugin = candidate("feed-builder", "1.0.2")
    row = {"url": SOURCE, "id": 7, "title": "X", "published": "not-a-time"}
    chan = {"id": "urn:feed", "title": "X", "description": "D", "link": SOURCE}
    rss, = process(plugin, [row], {"format": "rss", "channel": chan})
    assert rss["warnings"] and ET.fromstring(rss["content"]).find(".//pubDate") is None
    with pytest.raises(ValueError, match="时间"):
        process(plugin, [row], {"format": "atom", "channel": chan})
    row["published"] = "2026-06-02T13:05:00+01:00"
    atom, = process(plugin, [row], {"format": "atom", "channel": chan})
    assert ET.fromstring(atom["content"]).find("{*}entry/{*}updated").text == "2026-06-02T12:05:00Z"
