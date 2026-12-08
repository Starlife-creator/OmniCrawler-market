"""Rehearse all templates from a *local signed catalog* through the real CLI. No live websites."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from omnicrawler import __version__
from omnicrawler.plugins.market_client import fetch_catalog_verified, verify_installed_template


def check(entry, source, key):
    tid, version = entry["id"], entry["version"]
    with tempfile.TemporaryDirectory(prefix="template-cli-") as tmp:
        project = Path(tmp)
        config = project / "task.yaml"
        config.write_text(yaml.safe_dump({
            "project": {"name": "template-install-audit"}, "source": {"kind": "rest", "seeds": ["https://example.invalid"]},
            "plugins": {"catalog_url": str(source), "trust_public_key": str(key)},
        }), encoding="utf8")
        result = {"id": tid, "version": version, "range": entry.get("compatible_core"),
                  "package_manifest": bool(entry.get("package_manifest_file")), "verified": False}
        try:
            out = subprocess.run([sys.executable, "-m", "omnicrawler", "templates", "install", tid, "-c", str(config),
                                  "--expect-version", version], cwd=project, capture_output=True,
                                 text=True, timeout=60, check=False)
            if out.returncode:
                result.update(exit_code=out.returncode, reason=(out.stderr or out.stdout)[-450:].replace(tmp, "<project>"))
                return result
            dest = project / "templates_installed"
            ok, why = verify_installed_template(dest, tid, str(key))
            if not ok:
                result["reason"] = str(why).replace(tmp, "<project>")
                return result
            actual = yaml.safe_load((dest/tid/"template.yaml").read_bytes())["template"]
            if actual.get("id") == tid and str(actual.get("version")) == version:
                result["verified"] = True
            else:
                result["reason"] = "installed identity or version differs from selected entry"
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, yaml.YAMLError) as exc:
            result["reason"] = f"{type(exc).__name__}: {exc}".replace(tmp, "<project>")[:450]
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market", type=Path, required=True)
    parser.add_argument("--trusted-key", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=2)
    args = parser.parse_args()
    market, key = args.market.resolve(), args.trusted_key.resolve()
    if not market.is_dir() or not key.is_file():
        parser.error("provide a local catalog directory and independently trusted public key")
    catalog = fetch_catalog_verified(str(market), str(key))
    with ThreadPoolExecutor(args.jobs) as pool:
        rows = list(pool.map(lambda e: check(e, market, key), catalog["templates"]))
    count = sum(r["verified"] for r in rows)
    report = {
        "host_version": __version__, "catalog_sequence": catalog.get("sequence"),
        "catalog_sha256": hashlib.sha256((market/"catalog.json").read_bytes()).hexdigest(),
        "scope": "CLI installation + verified identity/version, neither extraction nor live-site delivery",
        "verified_count": count, "total": len(rows), "rows": rows,
    }
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(f"{count}/{len(rows)} signed templates installed and verified")
    return 0 if rows and count == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
