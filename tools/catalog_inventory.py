#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read-only audit inventory of current listings, not proof of installation or runtime.

python tools/catalog_inventory.py --host-version 1.3.1
python tools/catalog_inventory.py --baseline previous-catalog.json [--catalog current-catalog.json]

With --baseline, exit 1 for added, removed or changed entries, 2 for an invalid input.
Top-level release metadata, JSON formatting and entry order do not invalidate item evidence.
The exact catalog byte hash is retained separately. A changed entry hash is conservative:
it includes all declared fields, including history, not only fields used by a given host.
Use generate_catalog.py --check for release validation. --trust-key adds an
offline, signed catalog/sample binding report, not installation or runtime proof.
Add --verify-plugin-packages to check plugin package manifests in the current tree.
The declared_plugin_roles matrix keeps every (plugin, role) separate. A role
marked needs_runtime is an acceptance obligation, never a passing runtime test.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from core_compatibility import SemVer, parse_compatible_core

_SHA = re.compile(r"[0-9a-f]{64}")
_SAMPLE = ("fixture.json", "expected.json", "body.txt")


GROUPS = {"plugins": "plugin", "components": "component", "templates": "template"}


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f"duplicate JSON key: {name}")
        result[name] = value
    return result


def _declared_sha(entry: dict, key: str) -> str | None:
    if key not in entry:
        return None
    value = entry[key]
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        raise ValueError(f"{entry['id']}: invalid {key}")
    return value


def _signed_template_samples(registry: Path, entry: dict, trust_source: str) -> dict:
    from catalog_lib.common import _require_contained
    from catalog_lib.signing import (
        _read_catalog_manifest,
        _verify_package_manifest_entry,
    )

    pin = _declared_sha(entry, "package_manifest_sha256")
    sample = {
        "catalog_package_manifest_sha256": pin,
        "package_manifest_status": "not_pinned",
        "sample_originals_status": "not_verified",
        "sample_original_sha256": {},
        "sample_channel": "unclassified",
    }
    if pin is None:
        return sample
    rel = entry.get("package_manifest_file")
    if not isinstance(rel, str) or not rel:
        raise ValueError(f"{entry['id']}: missing catalog package manifest reference")
    _verify_package_manifest_entry(registry, entry, trust_source, kind="template", require_maintainer=True)
    manifest_path = _require_contained(registry, registry, rel, "template manifest")
    manifest, _ = _read_catalog_manifest(entry, "template", manifest_path)
    sample["package_manifest_status"] = "verified_with_package_signatures"
    files = manifest["files"]

    def read_cases(prefix: str) -> dict[str, bytes]:
        result = {}
        for name in _SAMPLE:
            part = f"{prefix}/{name}"
            target = _require_contained(manifest_path.parent, manifest_path.parent, part, "fixed sample")
            if part not in files:
                # A signed package can be valid yet contain no fixed sample.
                continue
            payload = target.read_bytes()
            if files[part] != "sha256:" + hashlib.sha256(payload).hexdigest():
                raise ValueError(f"{entry['id']}: fixed sample bytes no longer match the signed manifest")
            result[name] = payload
        return result

    primary = read_cases("sample")
    if len(primary) != len(_SAMPLE):
        return sample
    info = json.loads(primary["fixture.json"], object_pairs_hook=_unique_fields)
    if not isinstance(info, dict) or not isinstance(info.get("url"), str) or not info["url"]:
        raise ValueError(f"{entry['id']}: invalid fixed-sample fixture")
    kind = info.get("verification_kind", "builtin_processor")
    if not isinstance(kind, str):
        raise TypeError(f"{entry['id']}: invalid sample verification_kind")
    sample["sample_originals_status"] = "verified"
    sample["sample_original_sha256"] = {
        name: files[f"sample/{name}"].removeprefix("sha256:") for name in _SAMPLE
    }
    sample["sample_channel"] = {
        "builtin_processor": "standard_fixed_sample",
        "specialized": "specialized_fixed_sample",
    }.get(kind, "unclassified")
    return sample


def _signed_plugin_package(registry: Path, entry: dict, trust_source: str) -> dict:
    from catalog_lib.signing import _verify_package_manifest_entry

    pin = _declared_sha(entry, "package_manifest_sha256")
    status = "not_pinned"
    if pin is not None:
        reference = entry.get("package_manifest_file")
        if not isinstance(reference, str) or not reference.strip():
            raise ValueError(f"{entry['id']}: missing catalog package manifest reference")
        _verify_package_manifest_entry(
            registry, entry, trust_source, kind="plugin", require_maintainer=True
        )
        status = "verified_with_package_signatures"
    return {
        "catalog_package_manifest_sha256": pin,
        "package_manifest_status": status,
    }


def _signed_evidence(
    path: Path, catalog: dict, rows: list[dict], trust_key: Path, signature: bytes,
    *, verify_plugin_packages: bool = False,
) -> dict:
    registry = path.parent.resolve()
    subject_hashes = {(r["kind"], r["id"]): r["entry_sha256"] for r in rows}
    subjects = []
    counts = dict.fromkeys(("standard_fixed_sample", "specialized_fixed_sample", "unclassified"), 0)
    for group in ("templates", "components"):
        kind = GROUPS[group]
        for entry in catalog[group]:
            row = {"kind": kind, "id": entry["id"], "version": entry["version"],
                   "entry_sha256": subject_hashes[kind, entry["id"]],
                   "host_execution_status": "not_run"}
            if kind == "template":
                row.update(_signed_template_samples(registry, entry, str(trust_key)))
                counts[row["sample_channel"]] += 1
            else:
                row["catalog_recipe_sha256"] = _declared_sha(entry, "recipe_digest")
                row["catalog_package_manifest_sha256"] = _declared_sha(entry, "package_manifest_sha256")
                row["package_manifest_status"] = (
                    "pin_declared_not_verified" if row["catalog_package_manifest_sha256"] else "not_pinned"
                )
            subjects.append(row)
    evidence = {
        "catalog_signature_status": "verified_with_explicit_public_key",
        "catalog_signature_sha256": hashlib.sha256(signature).hexdigest(),
        "sample_channels": counts,
        "items": sorted(subjects, key=lambda row: (row["kind"], row["id"])),
    }
    if verify_plugin_packages:
        evidence["plugin_packages"] = [
            {
                "kind": "plugin", "id": entry["id"], "version": entry["version"],
                "entry_sha256": subject_hashes["plugin", entry["id"]],
                "host_execution_status": "not_run",
                **_signed_plugin_package(registry, entry, str(trust_key)),
            }
            for entry in sorted(catalog["plugins"], key=lambda entry: entry["id"])
        ]
    return evidence


def inventory(
    path: Path, host_version: str | None, *, trust_key: Path | None = None,
    verify_plugin_packages: bool = False,
) -> dict:
    if verify_plugin_packages and trust_key is None:
        raise ValueError("plugin package verification requires an explicit trust key")
    data = path.read_bytes()
    signature = None
    if trust_key is not None:
        from catalog_lib.signing import verify_against_roots

        signature = path.with_name(path.name + ".sig").read_bytes()
        valid, _ = verify_against_roots(path.parent, data, signature, trust_source=str(trust_key))
        if not valid:
            raise ValueError("catalog signature does not match the explicit public key")
    catalog = json.loads(data, object_pairs_hook=_unique_fields)
    if not isinstance(catalog, dict):
        raise TypeError("catalog must be an object")
    host = SemVer.parse(host_version) if host_version is not None else None
    rows: list[dict] = []
    counts: dict[str, int] = {}
    role_rows: list[dict] = []
    for group, kind in GROUPS.items():
        entries = catalog.get(group)
        if not isinstance(entries, list):
            raise TypeError(f"{group}: expected a list")
        seen: set[str] = set()
        for entry in entries:
            if not isinstance(entry, dict) or not all(
                isinstance(entry.get(k), str) and entry[k].strip()
                for k in ("id", "version")
            ):
                raise ValueError(
                    f"{group}: expected entry with non-empty string id and version"
                )
            ident = entry["id"]
            if ident in seen:
                raise ValueError(f"{group}: duplicate id {ident}")
            seen.add(ident)
            gate = entry.get("compatible_core")
            if "compatible_core" in entry and not isinstance(gate, str):
                raise ValueError(f"{group}/{ident}: compatible_core must be a string")
            bounds = parse_compatible_core(gate) if gate is not None else None
            canonical = json.dumps(
                entry,
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
            row = {
                "kind": kind,
                "id": ident,
                "version": entry["version"],
                "compatible_core": gate,
                "entry_sha256": hashlib.sha256(canonical).hexdigest(),
            }
            if host is not None:
                row["host_gate"] = (
                    "not_declared"
                    if bounds is None
                    else "matches"
                    if bounds.contains(host)
                    else "excludes"
                )
            if kind == "plugin":
                roles = entry.get("plugin_types", [])
                if (
                    not isinstance(roles, list)
                    or any(
                        not isinstance(role, str) or not role.strip() for role in roles
                    )
                    or len(set(roles)) != len(roles)
                ):
                    raise ValueError(
                        f"{group}/{ident}: invalid or duplicate plugin_types declaration"
                    )
                for role in roles:
                    gate_result = row.get("host_gate")
                    role_rows.append(
                        {
                            "id": ident,
                            "role": role,
                            "version": entry["version"],
                            "entry_sha256": row["entry_sha256"],
                            "host_gate": gate_result,
                            "evidence_status": "requires_version_rejection"
                            if gate_result == "excludes"
                            else "needs_runtime",
                        }
                    )
            rows.append(row)
        counts[group] = len(seen)
    report = {
        "schema_version": 1,
        "catalog_sha256": hashlib.sha256(data).hexdigest(),
        "catalog_sequence": catalog.get("sequence"),
        "host_version": host_version,
        "counts": counts,
        "declared_plugin_roles": sorted(
            role_rows, key=lambda row: (row["id"], row["role"])
        ),
        "items": sorted(rows, key=lambda row: (row["kind"], row["id"])),
    }
    if signature is not None:
        assert trust_key is not None
        report["signed_evidence"] = _signed_evidence(
            path, catalog, rows, trust_key, signature,
            verify_plugin_packages=verify_plugin_packages,
        )
    return report


def changes(left: list[dict], right: list[dict]) -> list[dict]:
    def index(rows: list[dict]) -> dict:
        return {(r["kind"], r["id"]): r["entry_sha256"] for r in rows}

    old, new = index(left), index(right)
    return [
        {
            "kind": key[0],
            "id": key[1],
            "change": "added"
            if key not in old
            else "removed"
            if key not in new
            else "changed",
            "before_sha256": old.get(key),
            "after_sha256": new.get(key),
        }
        for key in sorted(old.keys() | new.keys())
        if old.get(key) != new.get(key)
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--catalog",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "catalog.json",
    )
    parser.add_argument(
        "--baseline", type=Path, help="previous catalog.json (not an inventory report)"
    )
    parser.add_argument(
        "--host-version", help="evaluate only the declared compatible_core constraint"
    )
    parser.add_argument(
        "--trust-key", type=Path,
        help="explicit Ed25519 public key; verify catalog.json.sig and report offline signed sample bindings",
    )
    parser.add_argument(
        "--verify-plugin-packages", action="store_true",
        help="with --trust-key, verify whole plugin packages for the current catalog only",
    )
    args = parser.parse_args(argv)
    if args.verify_plugin_packages and args.trust_key is None:
        parser.error("--verify-plugin-packages requires --trust-key")
    try:
        report = inventory(
            args.catalog, args.host_version, trust_key=args.trust_key,
            verify_plugin_packages=args.verify_plugin_packages,
        )
        if args.baseline is not None:
            baseline = inventory(args.baseline, args.host_version, trust_key=args.trust_key)
            report["baseline_catalog_sha256"] = baseline["catalog_sha256"]
            report["changes"] = changes(baseline["items"], report["items"])
    except (TypeError, ValueError, OSError) as exc:
        print(f"catalog inventory: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True, indent=2))
    return int(bool(report.get("changes")))


if __name__ == "__main__":
    raise SystemExit(main())
