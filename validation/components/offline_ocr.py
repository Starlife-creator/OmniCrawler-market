"""Read a trusted local catalog and content-addressed wheel cache. Verify real pixels.

Run in a network-disabled Linux environment, using an empty model cache. Never
download anything. Exit 1 if any requested pixel output was not obtained.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from omnicrawler.plugins.market_client import fetch_catalog_verified
from omnicrawler.services.component_install import install_catalog_recipe
from omnicrawler.services.component_recipe import check_compatibility, load_recipe
from omnicrawler.services.component_runner import (
    build_wheelpack_spec, component_runner_env, run_component, verify_component_files,
)
from omnicrawler.services.component_smoke import parse_smoke, verify_result

HERE = Path(__file__).resolve().parent
IDS = ("ocr-rapidocr", "tesseract-chi-sim", "ocr-easyocr", "ocr-doctr", "ocr-paddle")


def require_denied_network() -> None:
    """Do not rely just on optional library download flags or an empty proxy."""
    if not sys.platform.startswith("linux"):
        raise RuntimeError("this offline probe is validated for Linux; no other OS is implied")
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            sock = socket.socket(family, socket.SOCK_STREAM)
        except PermissionError:
            continue
        else:
            sock.close()
            raise RuntimeError("run with Internet socket creation denied for this process and its children")


def sha(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def pixel(entry, root: Path, caches, tmp: Path):
    cid = entry["id"]
    update = {"id": cid, "version": entry["version"], "recipe_digest": entry["recipe_digest"]}
    rec = load_recipe(root / entry["recipe_file"])
    selected = {a["url"]: a for a in check_compatibility(rec)}

    def cached(url, dst):
        item = selected[url]
        for directory in caches:
            path = directory / item["sha256"]
            if path.is_file():
                if path.stat().st_size != item["size"] or sha(path) != item["sha256"]:
                    raise ValueError("supplied cache bytes differ from signed recipe")
                shutil.copyfile(path, dst)
                return
        raise FileNotFoundError("missing cached artifact " + item["sha256"])

    dest = Path(install_catalog_recipe(
        str(root), entry["recipe_file"], entry["recipe_digest"], tmp / "installed",
        expected_id=cid, expected_version=entry["version"], downloader=cached,
    )["path"])
    update["selected_artifacts"] = len(selected)
    env = dict(os.environ)
    # Fresh cache, not the caller's credentials, downloads or model selections.
    home = tmp / "home"
    home.mkdir()
    env = {k: env[k] for k in ("PATH", "LC_ALL", "LANG", "SYSTEMROOT") if k in env}
    env.update(HOME=str(home), XDG_CACHE_HOME=str(home/"cache"), HF_HUB_OFFLINE="1",
               TRANSFORMERS_OFFLINE="1", PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="1",
               TORCH_HOME=str(home/"torch"), HF_HOME=str(home/"hf"), OMP_NUM_THREADS="1",
               OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", MPLBACKEND="Agg",
               DOCTR_MULTIPROCESSING_DISABLE="TRUE", PYTHONDONTWRITEBYTECODE="1")
    if cid == "tesseract-chi-sim":
        f = HERE/"fixtures/cjk.png"
        expected = "中文测试"
        exe = shutil.which("tesseract")
        if not exe:
            raise FileNotFoundError("system Tesseract executable not available")
        update["system_engine"] = subprocess.check_output([exe, "--version"], text=True, env=env).splitlines()[0]
        p = subprocess.run([exe, str(f), "stdout", "--tessdata-dir", str(dest/"tessdata"),
                            "-l", "chi_sim", "--psm", "7"], env=env, cwd=tmp,
                           capture_output=True, text=True, timeout=35, check=True)
        value = {"text": "".join(p.stdout.split())}
        update["scope"] = "signed language data + system Tesseract"
    else:
        expected = "OMNI42"
        f = HERE/"fixtures/latin.png"
        update["verified_files"] = verify_component_files(dest)
        spec = build_wheelpack_spec(dest)
        smoke = parse_smoke(rec)
        smoked = run_component(spec, smoke.payload, timeout=90)
        issues = verify_result(smoke, smoked)
        if issues:
            raise ValueError("recipe smoke failed: " + str(issues))
        update["declared_smoke"] = True
        # Use the same resolved wheel/native paths as the product worker, not
        # the host's Python packages; pass no project config or ambient model cache.
        runtime_env = component_runner_env(spec)
        env.update({k: runtime_env[k] for k in ("LD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH")
                    if k in runtime_env})
        p = subprocess.run([sys.executable, "-I", "-S", "-B", str(HERE/"_ocr_pixels_child.py"),
                            cid, str(spec.site_packages), str(f)], cwd=tmp, env=env,
                           capture_output=True, text=True, timeout=180, check=True)
        value = json.loads(next(l.removeprefix("PIXEL_RESULT ") for l in reversed(p.stdout.splitlines())
                                if l.startswith("PIXEL_RESULT ")))
        if "error" in value:
            value["error"] = value["error"].replace(str(tmp), "<temporary>")
        update["scope"] = "verified wheel library; not native .ocp or workbench"
    return {**update, "fixture_sha256": sha(f), "expected": expected, **value,
            "pixel_match": value.get("text") == expected}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market", type=Path, required=True)
    parser.add_argument("--trusted-key", type=Path, required=True,
                        help="already-trusted host public key; never infer trust from the tested catalog")
    parser.add_argument("--cache", type=Path, action="append", required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("ids", nargs="*", metavar="COMPONENT_ID")
    args = parser.parse_args()
    ids = args.ids or IDS
    if set(ids) - set(IDS):
        parser.error("unsupported component")
    require_denied_network()
    market = args.market.resolve()
    cat = fetch_catalog_verified(str(market), str(args.trusted_key.resolve()))
    entries = {e["id"]: e for e in cat["components"]}
    rows = []
    for cid in ids:
        try:
            with tempfile.TemporaryDirectory(prefix="ocr-pixels-") as tmp:
                rows.append(pixel(entries[cid], market, args.cache, Path(tmp)))
        except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError, StopIteration) as error:
            rows.append({"id": cid, "pixel_match": False, "error": f"{type(error).__name__}: {error}"[:650]})
        print(cid, "match" if rows[-1]["pixel_match"] else "not verified", flush=True)
    args.report.write_text(json.dumps({
        "os": platform.system(), "machine": platform.machine(), "python": platform.python_version(),
        "catalog_sha256": sha(market/"catalog.json"), "catalog_sequence": cat.get("sequence"),
        "model_cache": "new empty cache per engine", "internet_sockets": "denied",
        "items": rows, "all_pixel_outputs_verified": all(r["pixel_match"] for r in rows),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    return 0 if all(r["pixel_match"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
