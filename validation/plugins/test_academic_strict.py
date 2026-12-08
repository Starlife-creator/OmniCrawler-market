"""Opt-in acceptance with real signed worker and a fixture-only transport."""
from __future__ import annotations

import hashlib
import io
import shutil
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from reportlab.pdfgen import canvas

from omnicrawler.core.config import load_config
from omnicrawler.core.models import CrawlRequest, FetchResult
from omnicrawler.pipeline.registry import build_registry
from omnicrawler.plugins import plugin_subprocess_adapter, signing
from omnicrawler.plugins.identity import UserIdentity
from omnicrawler.plugins.package_manifest import MAINTAINER_SIGNATURE_NAME, MANIFEST_NAME, sign_creator_package
from omnicrawler.plugins.plugin_runtime import PluginNetworkClient
from omnicrawler.security.egress import EgressBroker
from omnicrawler.services.plugin_application import PluginApplicationService
from omnicrawler.state.state_store import StateStore


PLUGIN = "academic-paper-downloader"
VERSION = "0.9.1"
DOI = "10.48550/arxiv.9999.00001"
URL = "https://arxiv.org/pdf/arxiv.9999.00001"


def _fixture_pdf(doi: str) -> bytes:
    stream = io.BytesIO()
    output = canvas.Canvas(stream, invariant=1, pageCompression=0)
    output.drawString(72, 700, "Title: Synthetic Paper")
    output.drawString(72, 680, doi)
    output.showPage()
    output.save()
    return stream.getvalue()


@pytest.mark.parametrize("mismatch", [False, True])
def test_strict_source_and_processor_use_bound_files_and_artifacts(monkeypatch, tmp_path, mismatch):
    root = Path(__file__).resolve().parents[2]
    src = root / "candidates/plugins" / PLUGIN / VERSION
    install = tmp_path / "plugins_installed"
    pkg = install / PLUGIN
    shutil.copytree(src, pkg, ignore=shutil.ignore_patterns("*.pyc", "__pycache__"))
    identity = UserIdentity("fixture", Ed25519PrivateKey.generate(), datetime.now(UTC))
    manifest = sign_creator_package(pkg, package_type="plugin", package_id=PLUGIN, version=VERSION,
                                    identity=identity, legacy_target="plugin.py")
    private, public = signing.generate_keypair()
    (pkg / MAINTAINER_SIGNATURE_NAME).write_bytes(signing.sign_bytes((pkg / MANIFEST_NAME).read_bytes(), private))
    signing.sign_file(pkg / "plugin.py", private)
    trust = tmp_path / "trust.pub.pem"
    trust.write_bytes(public)
    service = PluginApplicationService(install, str(trust))
    preview = service.authorize_activation(service.preview_activation(PLUGIN))
    assert preview.artifact_sha256 == manifest.manifest_sha256 and "temp:write" in preview.permissions
    work = tmp_path / "work"
    work.mkdir()
    (work / "bibliography.csv").write_text(f'DOI,Title,Authors\n{DOI},Synthetic Paper,A. Example\n', encoding="utf-8")
    app = tmp_path / "task.yml"
    app.write_text(yaml.safe_dump({
        "project": {"name": "fixture", "workspace": "work"},
        "source": {"kind": PLUGIN, "file": "bibliography.csv", "incremental": False, "level": 1},
        "plugins": service.enable_project_plugin({
            "signature_policy": "strict", "trust_public_key": str(trust), "paths": ["plugins_installed/"],
        }, preview),
    }), encoding="utf-8")
    cfg = load_config(app)
    content = _fixture_pdf("10.48550/arxiv.9999.00002" if mismatch else DOI)
    calls = []

    def transport(_self, url, *, method, headers):
        assert method == "GET" and urlsplit(url).hostname == "arxiv.org"
        request = CrawlRequest(url)
        calls.append(url)
        if urlsplit(url).path == "/robots.txt":
            return FetchResult(request, url, 200, {"Content-Type": "text/plain"}, b"User-agent: *\nAllow: /\n", 0)
        assert url == URL
        return FetchResult(request, url, 200, {"Content-Type": "application/pdf"}, content, 0)

    observed = []
    drive = plugin_subprocess_adapter.drive_loop

    def observe(session, broker, operation, payload, **kwargs):
        result = drive(session, broker, operation, payload, **kwargs)
        if operation == "processor.process":
            observed.append((result.get("errors"), list(broker.op_counts.items())))
        return result

    monkeypatch.setattr(plugin_subprocess_adapter, "drive_loop", observe)
    # Only the transport boundary is a fixture. Every worker, grant, scoped
    # file read, temp lease, PDF integrity check and artifact commit is real.
    monkeypatch.setattr(PluginNetworkClient, "fetch", transport)
    reg = build_registry(cfg, egress=EgressBroker(cfg))
    state = StateStore(work / "fixture.sqlite3")
    try:
        reg.bind_plugin_runtime(config=cfg, state_store=state)
        reg.bind_plugin_run(state.start_run("fixture", str(app)))
        assert PLUGIN in reg.sources and PLUGIN in reg.processors, reg.plugin_errors
        seed, = reg.sources[PLUGIN](cfg).seed()
        assert seed.meta["paper"]["doi"] == DOI
        assert seed.meta["paper"]["title"] == "Synthetic Paper"
        seed = replace(seed, meta={**seed.meta, "paper": {**seed.meta["paper"], "publisher": "arxiv", "is_oa": True}})
        processor = reg.processors[PLUGIN](cfg, {"level": 1, "incremental": False})
        response = FetchResult(seed, seed.url, 200, {"Content-Type": "application/json"}, b"{}", 0)
        if mismatch:
            with pytest.raises(RuntimeError, match="pdf_invalid"):
                processor.process(response)
            assert not any(p.read_bytes() == content for p in work.rglob("*.pdf"))
        else:
            result = processor.process(response)
            assert len(result.records) == 1, observed
            row, = result.records
            assert row.data["doi"] == DOI and row.data["verified"] is True, row.data
            assert row.data["artifact_id"] and row.data["sha256"] == hashlib.sha256(content).hexdigest()
            assert any(p.read_bytes() == content for p in work.rglob("*.pdf"))
        assert URL in calls
        assert not (pkg / ".apd_locks").exists() and not (work / ".apd_locks").exists()
    finally:
        reg.close()
        state.close()
