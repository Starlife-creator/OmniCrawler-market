"""Opt-in current host, signed ephemeral candidate, full Pipeline.run and real artifacts; no network."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from reportlab.pdfgen.canvas import Canvas

from omnicrawler.core.config import load_config
from omnicrawler.core.models import CrawlRequest, FetchResult
from omnicrawler.fetching.http_client import HTTPFetcher
from omnicrawler.pipeline.core import Pipeline
from omnicrawler.plugins import signing
from omnicrawler.plugins.identity import UserIdentity
from omnicrawler.plugins.package_manifest import MAINTAINER_SIGNATURE_NAME, MANIFEST_NAME, sign_creator_package
from omnicrawler.plugins.plugin_broker_artifacts import BrokerArtifactsMixin
from omnicrawler.plugins.plugin_broker_contracts import CapabilityError, E_RESOURCE
from omnicrawler.plugins.plugin_runtime import PluginNetworkClient
from omnicrawler.security.policy import NetworkTargetPolicy, RobotsPolicy
from omnicrawler.services.plugin_application import PluginApplicationService

P = "academic-paper-downloader"
V = "0.9.2"
D = "10.3390/omni.123"
CROSSREF = "https://api.crossref.org/works/10.3390%2Fomni.123"
PDF_URL = "https://www.mdpi.com/10.3390/omni.123/pdf"


def _install(tmp, name=P, version=V):
    src = Path(__file__).resolve().parents[1] / "plugins" / name / version
    folder = tmp / "plugins_installed"
    pkg = folder / name
    shutil.copytree(src, pkg, ignore=shutil.ignore_patterns("*.pyc", "__pycache__"))
    identity = UserIdentity("fixture", Ed25519PrivateKey.generate(), datetime.now(UTC))
    manifest = sign_creator_package(pkg, package_type="plugin", package_id=name, version=version,
                                    identity=identity, legacy_target="plugin.py")
    private, public = signing.generate_keypair()
    (pkg / MAINTAINER_SIGNATURE_NAME).write_bytes(signing.sign_bytes((pkg / MANIFEST_NAME).read_bytes(), private))
    signing.sign_file(pkg / "plugin.py", private)
    trust = tmp / "trust.pub.pem"
    trust.write_bytes(public)
    service = PluginApplicationService(folder, str(trust))
    granted = service.authorize_activation(service.preview_activation(name))
    assert granted.artifact_sha256 == manifest.manifest_sha256
    return service.enable_project_plugin({"signature_policy": "strict", "trust_public_key": str(trust),
                                         "paths": ["plugins_installed/"]}, granted)


@pytest.mark.skipif(not os.environ.get("OMNI_TEST_MARKET_ROOT"), reason="opt-in full host + native isolation")
@pytest.mark.parametrize("scenario", ["good", "blocked_csv", "wrong_doi", "corrupt", "encrypted_blank"])
def test_true_pipeline_reports_and_primary_delivery(monkeypatch, tmp_path, scenario):
    partial = scenario == "blocked_csv"
    rejected = scenario in {"wrong_doi", "corrupt", "encrypted_blank"}
    import pypdf
    assert pypdf.__version__ == "6.18.0", "revalidation fixture pinned to the actual new host parser"
    work = tmp_path / "work"
    work.mkdir()
    (work / "input.csv").write_text(f"DOI,Title,Authors\n{D},Synthetic Paper,A. Example\n", encoding="utf-8")
    opts = {"project": {"name": "fixture", "workspace": "work"},
            "source": {"kind": P, "file": "input.csv", "incremental": False, "level": 1, "seed_provider":"crossref"},
            "extract": {"mode": P, "processor_options": {P: {"level": 1, "incremental": False}}},
            "http":{"auto_browser_fallback":False}, "crawl":{"max_pages":1,"max_depth":0,"concurrency":1},
            "plugins": _install(tmp_path)}
    if partial:
        opts["outputs"] = {"privacy":{"enabled":True,"rules":[{"path":["title"], "action":"remove"}]}}
    app = tmp_path / "task.yaml"
    app.write_text(yaml.safe_dump(opts), encoding="utf-8")
    cfg = load_config(app)
    buf = io.BytesIO()
    canvas = Canvas(buf, invariant=1)
    canvas.drawString(72, 700, "Title: Synthetic Paper")
    canvas.drawString(72, 680, "10.3390/wrong" if scenario == "wrong_doi" else D)
    canvas.showPage()
    canvas.save()
    data = buf.getvalue()
    if scenario == "corrupt":
        data = b"%PDF-1.7\ninvalid pdf\n%%EOF"
    if scenario == "encrypted_blank":
        out = io.BytesIO()
        writer = pypdf.PdfWriter(clone_from=io.BytesIO(data))
        writer.encrypt("", "owner")
        writer.write(out)
        data = out.getvalue()
    used = []

    # Only DNS/transport boundary responses are synthetic. Destination policy,
    # robots parsing, broker, registry, sandbox, record DB and artifact IO are real.
    def resolve(self, host, port):
        assert host in {"api.crossref.org", "www.mdpi.com"}
        return ("93.184.216.34",)
    monkeypatch.setattr(NetworkTargetPolicy, "addresses", resolve)
    class RobotsResponse(io.BytesIO):
        headers = {}
        def geturl(self):
            return self.url
    class RobotsOpener:
        def open(self, request, timeout):
            assert request.full_url in {f"https://{host}/robots.txt" for host in ("api.crossref.org", "www.mdpi.com")}
            r = RobotsResponse(b"User-agent: *\nAllow: /\n")
            r.url = request.full_url
            return r
    monkeypatch.setattr(RobotsPolicy, "_safe_opener", lambda self: RobotsOpener())
    def seed_fetch(self, request):
        used.append(request.url)
        assert request.url == CROSSREF and request.method == "GET"
        return FetchResult(request, request.url, 200, {"Content-Type":"application/json"}, b'{"message":{"type":"journal-article"}}', 0)
    monkeypatch.setattr(HTTPFetcher, "fetch", seed_fetch)
    def pdf_fetch(self, url, *, method, headers):
        used.append(url)
        assert method == "GET" and urlsplit(url).hostname == "www.mdpi.com"
        if url.endswith("/robots.txt"):
            return FetchResult(CrawlRequest(url), url, 200, {"Content-Type": "text/plain"}, b"User-agent: *\nAllow: /\n", 0)
        assert url == PDF_URL
        return FetchResult(CrawlRequest(url), url, 200, {"Content-Type": "application/pdf"}, data, 0)
    monkeypatch.setattr(PluginNetworkClient, "fetch", pdf_fetch)
    if partial:
        original = BrokerArtifactsMixin._cap_artifact_stream_open
        def unavailable_csv(self, query):
            if query["name"].startswith("apd-report-") and query["name"].endswith(".csv"):
                raise CapabilityError(E_RESOURCE, "fixture CSV unavailable")
            return original(self, query)
        monkeypatch.setattr(BrokerArtifactsMixin, "_cap_artifact_stream_open", unavailable_csv)
    with Pipeline(cfg) as pipe:
        assert P in pipe.registry.sources, pipe.registry.plugin_errors
        assert {k for k, v in pipe.registry.hooks.items() if v} == {"before_run", "after_run"}
        summary = pipe.run(max_pages=1)
        all_rows = pipe.state.rows("SELECT data_json FROM records WHERE run_id=?", (summary["run_id"],))
        errors = pipe.state.rows("SELECT * FROM errors")
        if rejected:
            assert not all_rows and not list(work.rglob("*.pdf")), (errors, summary)
            assert "pdf_invalid" in str(errors) and "E_CONTRACT" not in str(errors), errors
            assert summary["status"] == "failed", summary
            assert CROSSREF in used and PDF_URL in used
            data = json.loads(next(work.rglob("apd-report-*-receipt.json")).read_text())
            assert data["success_count"] == 0 and data["processor_error_counts"].get("pdf_invalid",0) >= 1, data
            return
        assert summary["status"] == "succeeded", (summary, errors)
        assert len(all_rows) == 1, (errors, summary, used)
        row = json.loads(all_rows[0]["data_json"])
        assert row["verified"] is True and row["doi"] == D
        assert row["sha256"] == hashlib.sha256(data).hexdigest()
    assert CROSSREF in used and PDF_URL in used and any(p.read_bytes() == data for p in work.rglob("*.pdf"))
    receipt_path, = work.rglob("apd-report-*-receipt.json")
    receipt = json.loads(receipt_path.read_text())
    assert receipt["status"] == ("partial" if partial else "delivered"), receipt
    assert receipt["report_generated"] is (not partial)
    assert receipt["success_count"] == 1 and receipt["unverified_count"] == 0
    assert receipt["processor_error_counts"] == {}
    csv_path = list(work.rglob("apd-report-*.csv"))
    if partial:
        assert not csv_path and receipt["report_files"]["csv"]["status"] == "failed"
    else:
        stream = io.StringIO(csv_path[0].read_text(encoding="utf-8-sig"))
        assert list(csv.DictReader(stream))[0] == {"DOI": D, "Title": "Synthetic Paper",
                                                   "Artifact": row["artifact_id"], "Status":"SUCCESS"}
    html, = work.rglob("apd-report-*.html")
    if partial:
        assert "Synthetic Paper" not in html.read_text()
    assert (D in html.read_text() and hashlib.sha256(html.read_bytes()).hexdigest()
            == receipt["report_files"]["html"]["sha256"])


@pytest.mark.skipif(not os.environ.get("OMNI_TEST_MARKET_ROOT"), reason="opt-in full host + native isolation")
def test_signed_tideprint_scope_and_real_brokered_304(tmp_path):
    name = "tideprint-gate"
    opts = {"project": {"name": "fixture", "workspace": "work"},
            "source": {"kind":"url_list", "seeds":["https://local-fixture.invalid/item"]},
            "plugins": _install(tmp_path, name, "0.4.2")}
    app = tmp_path / "task.yaml"
    app.write_text(yaml.safe_dump(opts), encoding="utf-8")
    cfg = load_config(app)
    req = CrawlRequest("https://local-fixture.invalid/item")
    with Pipeline(cfg) as pipe:
        assert name in pipe.registry.processors, pipe.registry.plugin_errors
        assert {k for k,v in pipe.registry.hooks.items() if v} == {"before_run","before_fetch","after_fetch","after_run"}
        rid = pipe.state.start_run("test", str(app))
        pipe.registry.bind_plugin_run(rid)
        def event(status):
            resp = FetchResult(req, req.url, status, {"Content-Type":"text/plain"}, b"local" if status == 200 else b"", 0)
            out, = pipe._emit("after_fetch", run_id=rid, request=req, result=resp)
            return out["persistent_change"]
        pipe._emit("before_run", run_id=rid)
        assert event(304)["status"] == "unassessed"
        assert event(200)["status"] == "new"
        assert event(304)["status"] == "unchanged"
        assert pipe._emit("on_error", run_id=rid, error=ValueError("primary")) == []
