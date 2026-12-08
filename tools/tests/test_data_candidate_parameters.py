"""Offline contract regressions for data-parameter candidates. No external targets."""
import base64
import importlib.util
import json
import random
import string
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2] / "candidates" / "plugins"
VERSIONS = {"html-to-text": "1.0.2", "text-dedupe": "1.0.2", "microdata-to-records": "1.0.1",
            "url-canonicalizer": "1.0.2", "robots-preflight": "1.0.2", "academic-paper-downloader": "0.9.1"}


def candidate(name, monkeypatch):
    folder = ROOT / name / VERSIONS[name]
    monkeypatch.syspath_prepend(str(folder))
    spec = importlib.util.spec_from_file_location("candidate_" + name.replace("-", "_"), folder / "plugin.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def envelope(body, *, content_type="application/json", source="https://example.invalid/sample", options=None):
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    return {"result": {"final_url": source, "status": 200, "content_type": content_type.split(";")[0],
                       "headers": {"Content-Type": content_type}, "body_b64": base64.b64encode(data).decode()},
            "options": options or {}}


def test_response_charset_and_strict_decode(monkeypatch):
    mod = candidate("html-to-text", monkeypatch)
    text = "<p>東京</p>".encode("shift_jis")
    options = envelope(text, content_type='text/html; charset="Shift_JIS"')
    assert mod.handle("processor.process", options)["records"][0]["data"] == {"text": "東京"}
    options["result"]["headers"]["Content-Type"] = "text/html; charset=utf-8"
    with pytest.raises(ValueError, match="charset|字符集"):
        mod.handle("processor.process", options)
    options["options"]["encoding"] = "shift_jis"
    assert mod.handle("processor.process", options)["records"][0]["data"]["text"] == "東京"


@pytest.mark.parametrize("op", ["processor.process", "parser.process"])
def test_microdata_options_short_or_full_types(monkeypatch, op):
    mod = candidate("microdata-to-records", monkeypatch)
    raw = b"".join(('<div itemscope itemtype="https://schema.org/' + typ + '"><meta itemprop="name" content="' +
                    typ + '"></div>').encode() for typ in ["Product", "ProductGroup", "JobPosting"])
    def names(**options):
        return [r["data"]["name"] for r in mod.handle(op, envelope(raw, options=options))["records"]]
    assert names() == ["Product", "ProductGroup", "JobPosting"]
    assert names(item_type="Product") == names(types=["https://schema.org/Product"]) == ["Product"]
    assert names(item_type="Missing") == []


def test_zero_threshold_distinct_one_bit_and_identical(monkeypatch):
    mod = candidate("text-dedupe", monkeypatch)
    first = "".join(random.Random(334).choices(string.ascii_lowercase, k=300))
    second = first[:7] + ("q" if first[7] != "q" else "r") + first[8:]
    assert (mod.simhash(first) ^ mod.simhash(second)).bit_count() == 1
    def duplicates(**options):
        rows = mod.handle("processor.process", envelope([{"text": t} for t in [first, second, first]],
                                                        options=options))["records"]
        return [r["data"].get("_dup_of") for r in rows]
    assert duplicates(max_distance=0) == [None, None, 0]
    assert duplicates() == [None, 0, 0]


def test_preserve_business_identity_and_bracket_ipv6(monkeypatch):
    mod = candidate("url-canonicalizer", monkeypatch)
    def row(url, **options):
        return mod.handle("transformer.transform", {"record": {"data": {"url": url}}, "options": options})["data"]
    addr = "https://[2001:db8::1]:443/p?ref_id=A&utm_source=X"
    assert row(addr) == {"url": addr, "_url_key": "https://[2001:db8::1]/p?ref_id=A"}
    assert row(addr.replace("id=A", "id=B"))["_url_key"] != row(addr)["_url_key"]
    assert row("https://u:p@[2001:db8::1]:443/p") == {"url": "https://[2001:db8::1]/p",
                                                        "_url_key": "https://[2001:db8::1]/p"}
    assert row(addr.replace("443", "8443"), replace_source=True)["url"].startswith("https://[2001:db8::1]:8443/")
    assert row("https://example.invalid/?fbclid_suffix=A")["_url_key"].endswith("fbclid_suffix=A")


def test_offline_robots_case_and_unknown(monkeypatch):
    mod = candidate("robots-preflight", monkeypatch)
    result = envelope(b"User-agent: TestBot\nDisallow: /Private\n", source="https://example.invalid/robots.txt",
                      options={"user_agent": "testbot", "urls": ["https://example.invalid/Private",
                               "https://example.invalid/private", "https://other.invalid/Private"]})
    assert [it["data"]["allowed"] for it in mod.handle("processor.process", result)["records"]] == [False, True, None]
    result["result"]["status"] = 503
    assert mod.handle("processor.process", result)["records"][0]["data"]["allowed"] is None


def test_academic_processor_uses_request_metadata_never_response_body(tmp_path, monkeypatch):
    mod = candidate("academic-paper-downloader", monkeypatch)
    monkeypatch.chdir(tmp_path)
    observed = []
    def observe(paper, config, workspace, progress):
        observed.append((paper["doi"], config["level"]))
        return {"records": []}
    monkeypatch.setattr(mod, "_process_download", observe)
    payload = envelope({"paper": {"doi": "never-use-remote-value"}}, options={"level": 1})
    payload["result"]["request"] = {"meta": {"paper": {"doi": "10.1234/fixture"}}}
    mod.handle("processor.process", payload)
    mod.handle("processor.process", {"paper": {"doi": "10.1234/fixture"}, "config": {"level": 1}})
    assert observed == [("10.1234/fixture", 1)] * 2
    payload["result"]["request"] = {"meta": {}}
    with pytest.raises(ValueError, match="doi"):
        mod.handle("processor.process", payload)


def test_host_envelope_source_url_fallback_does_not_create_an_empty_field(monkeypatch):
    adapter = pytest.importorskip("omnicrawler.plugins.plugin_subprocess_adapter")
    from omnicrawler.core.models import ExtractedRecord
    mod = candidate("url-canonicalizer", monkeypatch)
    record = ExtractedRecord("https://example.invalid/p?ref_id=A&utm_source=X", "item", {"title": "Only title"})
    class Transport:
        # Test fixture for data shape, not acceptance of the real worker.
        def call(self, op, payload):
            return mod.handle(op, payload)
    assert adapter.SubprocessTransformerAdapter(Transport()).transform(record) == {
        "title": "Only title", "_url_key": "https://example.invalid/p?ref_id=A"}
    assert adapter.SubprocessTransformerAdapter(Transport(), options={"field": "link"}).transform(record) == {
        "title": "Only title"}
