"""Check official baselines and unsigned fixture overlays. All extraction is offline."""
from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any

from omnicrawler import __version__
from omnicrawler.plugins.market_client import (
    download_template_and_verify,
    fetch_catalog_verified,
    verify_installed_template,
)
from omnicrawler.plugins.market_eligibility import catalog_compatibility
from omnicrawler.services.market_template_trial import preview_sample, sample_present, sample_preview_kind
from omnicrawler.services.template_verification import _read_bounded, verify_fixture
from omnicrawler.templates.template_catalog import TemplateCatalog

HERE = Path(__file__).resolve().parent
CASES = ("fixture.json", "body.txt", "expected.json")
SPECIALIZED_DIAGNOSTICS = {
    "固定样本复验只支持内置HTML/JSON处理器，扩展任务需独立验收",
    "固定样本复验只支持HTML/JSON",
}


class TransientStore:
    """Never write sample evidence to a real project or recommendation history."""

    def record(self, report: dict[str, Any]) -> None:
        pass


def _paths(root: Path, template_id: str) -> tuple[Path, Path, Path]:
    folder = (root / template_id / "sample").resolve()
    if not folder.is_relative_to(root.resolve()):
        raise ValueError("template sample directory escapes overlay root")
    return tuple(folder / name for name in CASES)


def _json(path: Path) -> Any:
    return json.loads(_read_bounded(path))


def inspect_entry(
    entry: dict[str, Any], market: Path, trust: Path, installed: Path,
    overlays: Path,
) -> dict[str, Any]:
    tid = entry["id"]
    row: dict[str, Any] = {"id": tid, "version": entry["version"]}
    try:
        status, detail = catalog_compatibility(entry)
        if status != "compatible":
            return {**row, "source": "catalog", "status": status, "reason": detail}
        template_path = download_template_and_verify(tid, str(market), installed, str(trust))
        ok, why = verify_installed_template(installed, tid, str(trust))
        if not ok:
            raise ValueError(f"installed template verification failed: {why}")
        row["official_install"] = True
        root = template_path.parent
        row["template_sha256"] = hashlib.sha256(template_path.read_bytes()).hexdigest()
        if sample_present(root):
            row["source"] = "already_signed"
            if sample_preview_kind(root) == "specialized":
                return {**row, "status": "needs_specialized_route",
                        "reason": "signed specialized fixture; run the separate pipeline check"}
            try:
                _, _, result = preview_sample(root, entry, str(trust))
            except ValueError as exc:
                if str(exc) in SPECIALIZED_DIAGNOSTICS:
                    return {**row, "status": "needs_specialized_route", "reason": str(exc)}
                raise
        else:
            row["source"] = "unsigned_overlay"
            descriptor, body, expected = _paths(overlays, tid)
            if not all(p.is_file() for p in (descriptor, body, expected)):
                return {**row, "status": "missing_overlay"}
            spec = _json(descriptor)
            truth = _json(expected)
            if not isinstance(spec, dict) or not isinstance(spec.get("url"), str):
                raise ValueError("fixture descriptor needs an illustrative URL")
            if not isinstance(spec.get("parameters", {}), dict):
                raise ValueError("fixture parameters must be an object")
            if not isinstance(truth, list) or len(truth) < 2 or any(not isinstance(x, dict) for x in truth):
                raise ValueError("new sample needs at least two distinct toy records or assertions")
            distinct = {json.dumps(x, ensure_ascii=False, sort_keys=True, allow_nan=False) for x in truth}
            if len(distinct) < 2:
                raise ValueError("sample rows must not be duplicates")
            row["overlay_sha256"] = {
                p.name: hashlib.sha256(_read_bounded(p)).hexdigest() for p in (descriptor, body, expected)
            }
            try:
                result = verify_fixture(
                    TemplateCatalog(root), tid, spec["url"], body, expected,
                    values=spec.get("parameters", {}), store=TransientStore(),
                )
            except ValueError as exc:
                # Exact known host-boundary failures only; malformed samples still fail.
                if str(exc) in SPECIALIZED_DIAGNOSTICS:
                    return {**row, "status": "needs_specialized_route", "reason": str(exc)}
                raise
        return {**row, "status": "passed" if result["ok"] else "failed",
                **{k: result[k] for k in (
                    "expected_records", "actual_records", "boundary", "diagnostic", "first_difference"
                ) if k in result}}
    except Exception as exc:
        detail = str(exc).replace(str(installed), "<installed>").replace(str(overlays), "<overlay>")
        return {**row, "status": "error", "reason": f"{type(exc).__name__}: {detail}"[:400]}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--market", type=Path, required=True)
    p.add_argument("--trusted-key", type=Path, required=True)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--overlays", type=Path, default=HERE)
    p.add_argument("--allow-specialized-route", action="store_true",
                   help="report out-of-scope as non-passing evidence without failing this inventory command")
    p.add_argument("--allow-incompatible", action="store_true",
                   help="keep explicitly incompatible entries in the report without failing inventory")
    args = p.parse_args()
    market, trust, overlays = args.market.resolve(), args.trusted_key.resolve(), args.overlays.resolve()
    if not market.is_dir() or not trust.is_file() or not overlays.is_dir():
        p.error("market and overlays must be local directories, and the independent trust key must be a local file")
    catalog = fetch_catalog_verified(str(market), str(trust))
    with tempfile.TemporaryDirectory(prefix="omni-template-sample-audit-") as tmp:
        rows = [inspect_entry(e, market, trust, Path(tmp) / str(i), overlays)
                for i, e in enumerate(catalog["templates"])]
    counts: dict[str, int] = {}
    for row in rows:
        key = f"{row.get('source', 'setup')}:{row['status']}"
        counts[key] = counts.get(key, 0) + 1
    report = {"catalog_sequence": catalog["sequence"], "host_version": __version__,
              "counts": counts, "signed_install_count": sum(r.get("official_install", False) for r in rows),
              "rows": rows, "network_accessed": False}
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(json.dumps(counts, ensure_ascii=False, sort_keys=True))
    acceptable = {"passed"} | ({"needs_specialized_route"} if args.allow_specialized_route else set())
    if args.allow_incompatible:
        acceptable.add("incompatible")
    return 0 if rows and all(row["status"] in acceptable for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
