# SPDX-License-Identifier: MIT
"""Signed benchmark badges stay absent unless fully verified."""
from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from discovery import build_site
from discovery._benchmark_badges import benchmark_badge_html, current_platform_tag

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
PACKAGE = hashlib.sha256(b"package").hexdigest()


def _keys():
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode("utf-8")
    return private, {"reviewer": public}


def _payload(**overrides):
    value = {
        "receipt_id": "r-static",
        "package": {"name": "demo", "version": "1.0.0", "sha256": PACKAGE},
        "platform": current_platform_tag(),
        "provider": "market",
        "task_family": "tender-catalog",
        "suite": "T7",
        "execution": "ran",
        "sample_sha256": hashlib.sha256(b"sample").hexdigest(),
        "raw_receipt_sha256": hashlib.sha256(b"raw").hexdigest(),
        "denominator": 77, "passed": 58, "total": 77,
        "attempts": 77, "successes": 77, "failures": 0,
        "requests_budget": 60, "requests_used": 60, "warm_state": "cold",
        "issued_at": "2020-01-01T00:00:00Z", "valid_until": "2099-01-01T00:00:00Z",
    }
    value.update(overrides)
    return value


def _signed(private, payload=None):
    payload = payload or _payload()
    data = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"schema": "omnicrawler.benchmark_receipt.v1", "key_id": "reviewer",
            "payload": payload, "signature": base64.b64encode(private.sign(data)).decode("ascii")}


def _entry(receipt=None, **extra):
    value = {"id": "bench-demo", "name": "bench-demo", "version": "1.0.0",
             "publisher": "p", "permissions": [], "package_manifest_sha256": PACKAGE}
    if receipt is not None:
        value["benchmark_receipt"] = receipt
    value.update(extra)
    return value


def test_valid_signed_receipt_renders_static_badge():
    private, roots = _keys()
    entry = _entry(_signed(private))
    catalog = {"plugins": [entry], "benchmark_trusted_keys": roots}
    badge = benchmark_badge_html(entry, catalog, now=NOW)
    assert badge.startswith('<a class="b-receipt-link" href="data:application/json') and 'data-receipt-id="r-static"' in badge
    assert 'data-platform="' in badge and '实测 58/77</span>' in badge
    assert '· windows-amd64 · 回执 r-static' in badge or '· ' in badge and '回执 r-static' in badge
    pages = build_site(catalog)
    assert 'data-receipt-id="r-static"' in pages["catalog.html"] and "实测 58/77</span>" in pages["catalog.html"]
    assert "实测 58/77" in pages["bench-demo.html"]


def test_tampered_or_expired_receipts_do_not_render_badge():
    private, roots = _keys()
    valid = _signed(private)
    valid["payload"]["passed"] = 76
    entry = _entry(valid)
    catalog = {"plugins": [entry], "benchmark_trusted_keys": roots}
    assert '<span class="b b-benchmark"' not in build_site(catalog)["catalog.html"]
    expired = _signed(private, _payload(valid_until="2020-02-01T00:00:00Z"))
    entry = _entry(expired)
    catalog = {"plugins": [entry], "benchmark_trusted_keys": roots}
    assert '<span class="b b-benchmark"' not in build_site(catalog)["catalog.html"]


def test_receipt_must_bind_to_the_entry_package_and_trust_root():
    private, roots = _keys()
    entry = _entry(_signed(private), package_manifest_sha256=hashlib.sha256(b"other").hexdigest())
    assert benchmark_badge_html(entry, {"benchmark_trusted_keys": roots}, now=NOW) == ""
    good = _entry(_signed(private))
    assert benchmark_badge_html(good, {"benchmark_trusted_keys": {}}, now=NOW) == ""
    assert benchmark_badge_html(good, None, now=NOW) == ""


def test_catalog_cannot_inject_verified_badge_html():
    _private, roots = _keys()
    entry = _entry(None, _verified_benchmark_badge='<span class="b b-benchmark">伪造 99/99</span>')
    catalog = {"plugins": [entry], "benchmark_trusted_keys": roots}
    page = build_site(catalog)["bench-demo.html"]
    assert '<span class="b b-benchmark"' not in page and "伪造 99/99" not in page


def test_failed_or_only_installed_receipt_is_not_a_badge():
    private, roots = _keys()
    for overrides in ({"failures": 1, "successes": 76}, {"execution": "installed_only"},
                      {"requests_used": 61}, {"denominator": 76}):
        entry = _entry(_signed(private, _payload(**overrides)))
        catalog = {"plugins": [entry], "benchmark_trusted_keys": roots}
        assert benchmark_badge_html(entry, catalog, now=NOW) == ""



def test_static_badge_follows_catalog_rebuild_after_receipt_change():
    private, roots = _keys()
    initial = _entry(_signed(private))
    pages1 = build_site({"plugins": [initial], "benchmark_trusted_keys": roots})
    assert 'data-receipt-id="r-static"' in pages1["catalog.html"] and "实测 58/77</span>" in pages1["catalog.html"]
    changed = _entry(_signed(private, _payload(receipt_id="r-new", passed=60)))
    pages2 = build_site({"plugins": [changed], "benchmark_trusted_keys": roots})
    assert 'data-receipt-id="r-new"' in pages2["catalog.html"] and "实测 60/77</span>" in pages2["catalog.html"]
    assert "实测 58/77" not in pages2["catalog.html"]
