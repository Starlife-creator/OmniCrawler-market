"""Exercise sample routes that built-in fixed preview cannot or does not cover."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "templates"))
from strict_template_combos import load_signed_job  # noqa: E402
from test_template_candidates import endpoint, run_project  # noqa: E402,F401


def sample(tid):
    folder = HERE / tid / "sample"
    spec = json.loads((folder / "fixture.json").read_bytes())
    truth = json.loads((folder / "expected.json").read_bytes())
    return folder, spec, truth


def matches_projection(actual, truth):
    assert len(actual) == len(truth), (actual, truth)
    assert [{k: row[k] for k in expected} for row, expected in zip(actual, truth, strict=True)] == truth


@pytest.mark.parametrize("tid,plugin,mime", [
    ("environment/market/openmeteo-weather", "hourly-weather-rows", "application/json"),
    ("science/market/arxiv-oai", None, "application/xml"),
])
def test_sample_full_response_path(endpoint, tmp_path, tid, plugin, mime):
    origin, routes, _ = endpoint
    folder, spec, truth = sample(tid)
    payload = (folder / "body.txt").read_bytes()
    routes["/sample"] = lambda _: (200, mime, payload)
    task = load_signed_job(tmp_path, tid, spec.get("parameters", {}), plugin)
    task["source"]["seeds"] = [origin + "/sample"]
    result, sql, jsonl, _, errors = run_project(tmp_path, task, origin)
    assert result["status"] == "succeeded" and not errors, (result, errors)
    matches_projection(sql, truth)
    matches_projection(jsonl, truth)


@pytest.mark.parametrize("tid,parameter,plugin", [
    ("geodata/market/local-geojson", "geojson_file", None),
    ("transport/market/gtfs-stops", "stops_file", "csv-to-records"),
])
def test_sample_full_local_path(endpoint, tmp_path, tid, parameter, plugin):
    origin, _, _ = endpoint
    folder, spec, truth = sample(tid)
    params = spec.get("parameters", {})
    name = "sample.geojson" if plugin is None else "stops.txt"
    (tmp_path / name).write_bytes((folder / "body.txt").read_bytes())
    task = load_signed_job(tmp_path, tid, {**params, parameter: name}, plugin)
    result, sql, jsonl, _, errors = run_project(tmp_path, task, origin)
    assert result["status"] == "succeeded" and not errors, (result, errors)
    matches_projection(sql, truth)
    matches_projection(jsonl, truth)


def test_sample_gtfs_attachment_path(endpoint, tmp_path):
    origin, routes, _ = endpoint
    folder, _, _ = sample("transport/market/gtfs-static")
    files = sorted(path for path in folder.rglob("*.zip") if path.is_file())
    assert len(files) == 1, "supply one actual deterministic ZIP, not JSON disguised as ZIP"
    body = files[0].read_bytes()
    routes["/fixture.zip"] = lambda q: (200, "application/zip", body)
    task = load_signed_job(tmp_path, "transport/market/gtfs-static", {"feed_url": origin + "/fixture.zip"})
    result, sql, jsonl, _, errors = run_project(tmp_path, task, origin)
    assert result["status"] == "succeeded" and not errors, (result, errors)
    assert sql == jsonl == []  # This template delivers an attachment, not rows.
    with closing(sqlite3.connect(tmp_path / "work" / "state.sqlite3")) as db:
        (asset, digest), = db.execute("select local_path, sha256 from artifacts")
    assert Path(asset).read_bytes() == body
    assert digest == hashlib.sha256(body).hexdigest()
    with ZipFile(asset) as archive:
        assert archive.testzip() is None
        stops = archive.read("stops.txt")
        assert len(stops.splitlines()) >= 3
