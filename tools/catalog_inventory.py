#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read-only audit inventory of current listings, not proof of installation or runtime.

python tools/catalog_inventory.py --host-version 1.3.1
python tools/catalog_inventory.py --baseline previous-catalog.json [--catalog current-catalog.json]

With --baseline, exit 1 for added, removed or changed entries, 2 for an invalid input.
Top-level release metadata, JSON formatting and entry order do not invalidate item evidence.
The exact catalog byte hash is retained separately. A changed entry hash is conservative:
it includes all declared fields, including history, not only fields used by a given host.
Use generate_catalog.py --check for the catalog's trust and artifact checks.
The declared_plugin_roles matrix keeps every (plugin, role) separate. A role
marked needs_runtime is an acceptance obligation, never a passing runtime test.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from core_compatibility import SemVer, parse_compatible_core

GROUPS = {"plugins": "plugin", "components": "component", "templates": "template"}


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f"duplicate JSON key: {name}")
        result[name] = value
    return result


def inventory(path: Path, host_version: str | None) -> dict:
    data = path.read_bytes()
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
    return {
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
    args = parser.parse_args(argv)
    try:
        report = inventory(args.catalog, args.host_version)
        if args.baseline is not None:
            baseline = inventory(args.baseline, args.host_version)
            report["baseline_catalog_sha256"] = baseline["catalog_sha256"]
            report["changes"] = changes(baseline["items"], report["items"])
    except (TypeError, ValueError, OSError) as exc:
        print(f"catalog inventory: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True, indent=2))
    return int(bool(report.get("changes")))


if __name__ == "__main__":
    raise SystemExit(main())
