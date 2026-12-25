# SPDX-License-Identifier: MIT
"""Fail-closed rendering of signed benchmark badges for static market pages."""
from __future__ import annotations

import base64
import binascii
import html
import json
import platform
import urllib.parse
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from catalog_lib.signing import _verify_signature

_SCHEMA = "omnicrawler.benchmark_receipt.v1"
_PROVIDERS = frozenset({"builtin", "market", "handwritten"})


def current_platform_tag() -> str:
    return f"{platform.system().lower()}-{platform.machine().lower()}"


def _canonical(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _is_digest(value: object) -> bool:
    return (isinstance(value, str) and len(value) == 64
            and all(ch in "0123456789abcdef" for ch in value))


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _payload_ok(payload: object, *, expected_package: str, now: datetime,
                expected_platform: str | None = None) -> bool:
    if not isinstance(payload, Mapping):
        return False
    package = payload.get("package")
    if not isinstance(package, Mapping) or package.get("sha256") != expected_package:
        return False
    if not all(isinstance(package.get(key), str) and package.get(key) for key in ("name", "version")):
        return False
    if not _is_digest(payload.get("sample_sha256")) or not _is_digest(payload.get("raw_receipt_sha256")):
        return False
    if payload.get("provider") not in _PROVIDERS or payload.get("execution") != "ran":
        return False
    if payload.get("warm_state") not in {"cold", "warm"}:
        return False
    if not isinstance(payload.get("platform"), str) or not payload.get("platform").strip():
        return False
    if expected_platform is not None and payload.get("platform") != expected_platform:
        return False
    denominator, total, passed = (payload.get("denominator"), payload.get("total"), payload.get("passed"))
    attempts, successes, failures = (payload.get("attempts"), payload.get("successes"), payload.get("failures"))
    budget, used = (payload.get("requests_budget"), payload.get("requests_used"))
    if (type(denominator) is not int or denominator <= 0 or type(total) is not int or total != denominator
            or type(passed) is not int or passed < 0 or passed > total):
        return False
    if (type(attempts) is not int or attempts <= 0 or type(successes) is not int or successes != attempts
            or type(failures) is not int or failures != 0):
        return False
    if type(budget) is not int or budget <= 0 or type(used) is not int or used < 0 or used > budget:
        return False
    issued, until = _parse_time(payload.get("issued_at")), _parse_time(payload.get("valid_until"))
    if issued is None or until is None or not issued <= now < until:
        return False
    return isinstance(payload.get("receipt_id"), str) and bool(payload.get("receipt_id"))


def benchmark_badge_html(entry: Mapping[str, Any], catalog: Mapping[str, Any] | None, *,
                         now: datetime | None = None, expected_platform: str | None = None) -> str:
    """Return escaped badge HTML only for a valid signed receipt bound to this entry."""
    if not isinstance(catalog, Mapping):
        return ""
    roots = catalog.get("benchmark_trusted_keys")
    receipt = entry.get("benchmark_receipt")
    package_digest = entry.get("package_manifest_sha256")
    if not isinstance(roots, Mapping) or not roots or not isinstance(receipt, Mapping):
        return ""
    if not isinstance(package_digest, str) or not _is_digest(package_digest):
        return ""
    if receipt.get("schema") != _SCHEMA:
        return ""
    key_id = receipt.get("key_id")
    public_key = roots.get(key_id) if isinstance(key_id, str) else None
    signature_text = receipt.get("signature")
    payload = receipt.get("payload")
    if not isinstance(public_key, str) or not isinstance(signature_text, str) or not isinstance(payload, Mapping):
        return ""
    try:
        signature = base64.b64decode(signature_text, validate=True)
        canonical = _canonical(payload)
    except (binascii.Error, ValueError, TypeError):
        return ""
    if not _verify_signature(canonical, signature, public_key):
        return ""
    clock = now.astimezone(UTC) if now is not None else datetime.now(UTC)
    if not _payload_ok(payload, expected_package=package_digest, now=clock, expected_platform=expected_platform):
        return ""
    receipt_id = html.escape(str(payload["receipt_id"]), quote=True)
    platform_label = html.escape(str(payload["platform"]), quote=True)
    package = payload.get("package") if isinstance(payload.get("package"), Mapping) else {}
    summary = {
        "receipt_id": payload["receipt_id"], "platform": payload["platform"],
        "provider": payload.get("provider"), "task_family": payload.get("task_family"),
        "suite": payload.get("suite"), "warm_state": payload.get("warm_state"),
        "package": {k: package.get(k) for k in ("name", "version", "sha256")},
        "passed": payload["passed"], "denominator": payload["denominator"],
        "attempts": payload["attempts"], "failures": payload["failures"],
        "requests_budget": payload["requests_budget"], "requests_used": payload["requests_used"],
        "issued_at": payload["issued_at"], "valid_until": payload["valid_until"],
        "sample_sha256": payload["sample_sha256"], "raw_receipt_sha256": payload["raw_receipt_sha256"],
    }
    href = "data:application/json;charset=utf-8," + urllib.parse.quote(
        json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")), safe="")
    return (f'<a class="b-receipt-link" href="{html.escape(href, quote=True)}" download="receipt-{receipt_id}.json" rel="nofollow">'
            f'<span class="b b-benchmark" data-receipt-id="{receipt_id}" data-platform="{platform_label}" '
            f'title="回执 {receipt_id} · 平台 {platform_label}">'
            f'实测 {int(payload["passed"])}/{int(payload["denominator"])}</span></a> · {platform_label} · 回执 {receipt_id}')
