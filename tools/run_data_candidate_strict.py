"""Run the *default strict* adapter with fresh offline test signatures.

Example: PYTHONPATH=/host/src:/site python /market/tools/run_data_candidate_strict.py
No repository trust roots or private keys are read or changed. Candidate payloads
are copied into an isolated temporary project and verified before activation.
This tests candidate runtime, not publication, an application binary, or live sites.
"""
from __future__ import annotations

import argparse
import json
import logging
import random
import shutil
import string
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from omnicrawler.core.config import load_config
from omnicrawler.core.models import CrawlRequest, ExtractedRecord, FetchResult
from omnicrawler.pipeline.registry import build_registry
from omnicrawler.plugins import signing
from omnicrawler.plugins.identity import UserIdentity
from omnicrawler.plugins.package_manifest import MAINTAINER_SIGNATURE_NAME, MANIFEST_NAME, sign_creator_package
from omnicrawler.security.egress import EgressBroker
from omnicrawler.services.plugin_application import PluginApplicationService
from omnicrawler.state.state_store import StateStore

VERSIONS = {"csv-to-records": "1.0.3", "record-merge": "1.1.0", "xml-to-records": "1.0.2",
            "export-jsonl": "1.2.0", "feed-builder": "1.0.2", "html-to-text": "1.0.2",
            "microdata-to-records": "1.0.1", "text-dedupe": "1.0.2", "url-canonicalizer": "1.0.2",
            "robots-preflight": "1.0.2", "academic-paper-downloader": "0.9.1"}
URL = "https://example.invalid/fixture?ref_id=A&utm_source=X"


def exercise(name, reg, cfg):
    req = CrawlRequest(URL)
    def proc(body, options=None, ct="application/json", role="processor"):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        response = FetchResult(req, URL, 200, {"Content-Type": ct}, body, 0.01)
        res = getattr(reg, role + "s")[name](cfg, options or {}).process(response)
        return [r.data for r in res.records]
    if name == "csv-to-records":
        rows = proc('id\tname\r\n001\t"A\nB"\r\n002\tC\r\n'.encode(), ct="text/tab-separated-values")
        assert rows == [{"id": "001", "name": "A\nB"}, {"id": "002", "name": "C"}], rows
        return {"rows": rows}
    if name == "record-merge":
        rows = proc({"batches": [{"source": "A", "records": [{"a": "x|y", "b": "z"}, {"a": "x", "b": "y|z"}]},
                                 {"source": "B", "records": [{"a": "x|y", "b": "z", "price": 9}]},
                                 {"source": "C", "records": [{"a": "x|y", "b": "z", "price": 8}]}]},
                    {"key": ["a", "b"], "trust": ["A", "B", "C"]})
        assert len(rows) == 2 and rows[0]["price"] == 9 and rows[0]["_conflicts"][0]["kept_from"] == "B", rows
        return {"rows": len(rows), "kept_from": "B"}
    if name == "xml-to-records":
        x = b'<r xmlns:x="urn:a" xmlns:y="urn:b" y:id="B" x:id="A"/>'
        for role in ("processor", "parser"):
            rows = proc(x, ct="application/xml", role=role)
            assert rows[0]["@{urn:a}id"] == "A" and rows[0]["@{urn:b}id"] == "B", rows
        return {"roles": ["processor", "parser"], "attributes": rows[0]}
    if name in ("export-jsonl", "feed-builder"):
        state = StateStore(cfg.workspace / "fixture.db")
        try:
            rid = state.start_run("fixture", "fixture")
            article = {"id": "A", "url": URL, "content_html": "<p>body</p>", "published_gmt": "2026-11-30T12:00:00",
                       "title": "Fixture"}
            items = ([ExtractedRecord(URL, "item", {"n": str(i).zfill(3)}) for i in range(105)]
                     if name == "export-jsonl" else [ExtractedRecord(URL, "wp", article)])
            state.save_records(rid, req, items)
            other = state.start_run("unrelated", "other")
            state.save_records(other, req, [ExtractedRecord(URL, "item", {"wrong": "other-run"})])
            if name == "export-jsonl":
                filename = "fixture.jsonl"
                opts = {"name": filename}
            else:
                filename = "fixture-feed.json"
                opts = {"name": filename, "format": "json", "channel": {"title": "Feed"}}
            result = reg.exporters[name](cfg, state, rid, opts)
            data = next((cfg.workspace / "output").rglob(filename)).read_bytes()
            if name == "export-jsonl":
                assert [json.loads(l)["n"] for l in data.splitlines()] == [str(i).zfill(3) for i in range(105)]
            else:
                obj = json.loads(data)["items"]
                assert len(obj) == 1 and obj[0]["date_published"] == "2026-11-30T12:00:00Z" and obj[0]["url"] == URL
                assert obj[0]["content_html"] == "<p>body</p>"
                feed, = proc([{**article, "published_gmt": "bad-date"}], opts)
                assert "date_published" not in json.loads(feed["content"])["items"][0] and feed["warnings"]
            return {"count": result["count"], "artifact": filename, "size": len(data), "sha256": result["artifact"]["sha256"]}
        finally:
            state.close()
    if name == "html-to-text":
        rows = proc("<p>東京</p>".encode("shift_jis"), ct="text/html; charset=Shift_JIS")
        assert rows == [{"text": "東京"}], rows
        return {"rows": rows}
    if name == "microdata-to-records":
        raw = b'<div itemscope itemtype="https://schema.org/Product"><meta itemprop="name" content="P"></div><div itemscope itemtype="https://schema.org/JobPosting"><meta itemprop="name" content="J"></div>'
        for role in ("processor", "parser"):
            rows = proc(raw, {"item_type": "Product"}, "text/html", role)
            assert len(rows) == 1 and rows[0]["name"] == "P", rows
        return {"roles": ["processor", "parser"], "rows": rows}
    if name == "text-dedupe":
        x = "".join(random.Random(334).choices(string.ascii_lowercase, k=300))
        y = x[:7] + ("q" if x[7] != "q" else "r") + x[8:]
        data = [{"text": v} for v in [x, y, x]]
        result = [r.get("_dup_of") for r in proc(data, {"max_distance": 0})]
        assert result == [None, None, 0], result
        return {"dup_of": result}
    if name == "url-canonicalizer":
        def tr(data):
            value = reg.transformers[name](cfg).transform(ExtractedRecord(URL, "item", data))
            return value if isinstance(value, dict) else value.data
        first = tr({"url": "https://[2001:db8::1]:443/p?ref_id=A&utm_source=X"})
        fallback = tr({"title": "source envelope"})
        assert first["_url_key"] == "https://[2001:db8::1]/p?ref_id=A"
        assert fallback == {"title": "source envelope", "_url_key": "https://example.invalid/fixture?ref_id=A"}, fallback
        return {"key": first["_url_key"], "fallback": fallback}
    if name == "robots-preflight":
        opts = {"urls": ["https://example.invalid/Private", "https://example.invalid/private", "https://other.invalid/"]}
        flags = [r["allowed"] for r in proc(b"User-agent: *\nDisallow: /Private\n", opts, "text/plain")]
        assert flags == [False, True, None], flags
        return {"offline_preflight": flags}
    if name == "academic-paper-downloader":
        # Verify that the actual worker rejects a missing source DOI *before*
        # any attempted network retrieval. Positive downloader arguments are
        # covered in the independent no-network boundary-recorder test.
        try:
            proc(b"{}", {"level": 1})
        except Exception as exc:
            if "request.meta.paper.doi" not in str(exc):
                raise
            return {"case": "missing DOI rejected before network", "positive_download": "not tested"}
        raise AssertionError("processor accepted missing request.meta.paper.doi")
    raise ValueError(name)


def run(root, market, name, identity, private, public):
    project = root / name
    folder = project / "plugins_installed" / name
    payload = market / "candidates" / "plugins" / name / VERSIONS[name]
    shutil.copytree(payload, folder, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    signed = sign_creator_package(folder, package_type="plugin", package_id=name, version=VERSIONS[name],
                                  identity=identity, legacy_target="plugin.py")
    (folder / MAINTAINER_SIGNATURE_NAME).write_bytes(signing.sign_bytes((folder / MANIFEST_NAME).read_bytes(), private))
    signing.sign_file(folder / "plugin.py", private)
    trust = project / "fixture-trust.pub.pem"
    trust.write_bytes(public)
    service = PluginApplicationService(folder.parent, str(trust))
    preview = service.authorize_activation(service.preview_activation(name))
    assert preview.artifact_sha256 == signed.manifest_sha256 and preview.name == name
    task = project / "task.yaml"
    task.write_text(yaml.safe_dump({"project": {"name": "fixture", "workspace": "work"},
        "source": {"kind": "static_html", "seeds": [URL]},
        "plugins": service.enable_project_plugin({"signature_policy": "strict", "trust_public_key": str(trust),
                                                  "paths": ["plugins_installed/"]}, preview)}))
    cfg = load_config(task)
    cfg.workspace.mkdir(parents=True, exist_ok=True)
    reg = build_registry(cfg, egress=EgressBroker(cfg))
    try:
        if name not in [p.name for p in reg.plugins]:
            return {"status": "registration_blocked", "errors": reg.plugin_errors}
        try:
            return {"status": "pass", "observed": exercise(name, reg, cfg)}
        except Exception as exc:
            return {"status": "environment_blocked" if "E_UNSUPPORTED_ENV" in str(exc) else "business_or_worker_error",
                    "error": f"{type(exc).__name__}: {exc}"[:1300]}
    finally:
        reg.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--market", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--only", nargs="*", choices=list(VERSIONS))
    args = ap.parse_args()
    logging.basicConfig(level=logging.ERROR)
    identity = UserIdentity("fixture", Ed25519PrivateKey.generate(), datetime.now(UTC))
    private, public = signing.generate_keypair()
    results = []
    with tempfile.TemporaryDirectory(prefix="strict-fixture-") as td:
        for name in args.only or VERSIONS:
            try:
                result = run(Path(td), args.market, name, identity, private, public)
            except Exception as exc:
                result = {"status": "setup_or_registration_error", "error": f"{type(exc).__name__}: {exc}"[:1300]}
            result.update(id=name, version=VERSIONS[name], trust="temporary-test-pair")
            print(json.dumps(result, ensure_ascii=False, default=str), flush=True)
            results.append(result)
    return int(any(r["status"] != "pass" for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
