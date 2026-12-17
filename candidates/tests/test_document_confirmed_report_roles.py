"""Confirmed producer/reopener must share the host's fixed report-role contract.

The SQLite records, source bytes and report bodies are inert owned fixtures. No
parser, workbook renderer, network or production entry is invoked.
"""

import csv
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest


_PROJECT = "d" * 32
_CONFIGURED_ROLES = {
    "results_csv": "results.csv",
    "review_csv": "review_queue.csv",
    "long_csv": "field_values_long.csv",
    "documents_csv": "documents.csv",
    "errors_csv": "errors.csv",
    "excel": "extraction_results.xlsx",
    "pages_jsonl": "pages.jsonl",
    "text_manifest": "text_manifest.csv",
    "sources_csv": "sources.csv",
    "summary": "summary.json",
}


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _csv(path, headings, values):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(headings)
        writer.writerow(values)


def _stage(root, name, *, rename_result=False):
    stage = root / "generations" / name
    snapshot = stage / "inputs" / "0" / "not-a-real-pdf.pdf"
    snapshot.parent.mkdir(parents=True)
    raw = b"owned QA source bytes; this is not a PDF"
    snapshot.write_bytes(raw)
    source_hash = _sha(raw)
    sources = [{"sha256": source_hash, "source_url": "urn:owned", "snapshot": snapshot.relative_to(stage).as_posix()}]

    with closing(sqlite3.connect(stage / "snapshot.sqlite3")) as db, db:
        db.executescript("""
            CREATE TABLE project_identity(singleton INTEGER PRIMARY KEY, project_id TEXT);
            CREATE TABLE documents(doc_id TEXT, sha256 TEXT, status TEXT, page_count INTEGER, active INTEGER);
            CREATE TABLE pages(doc_id TEXT,page_no INTEGER,parse_method TEXT,ocr_status TEXT,
                               needs_ocr INTEGER,printable_chars INTEGER,native_text TEXT,final_text TEXT);
        """)
        db.execute("INSERT INTO project_identity VALUES (1,?)", (_PROJECT,))
        db.execute("INSERT INTO documents VALUES (?,?,'extracted',1,1)", (source_hash, source_hash))
        db.execute("INSERT INTO pages VALUES (?,1,'native','not_needed',0,3,'doc','doc')", (source_hash,))

    out = stage / "output"
    text = out / "text" / "owned.txt"
    text.parent.mkdir(parents=True)
    text_data = b"owned text body"
    text.write_bytes(text_data)
    roles = dict(_CONFIGURED_ROLES)
    if rename_result:
        roles["results_csv"] = "alternate-result.csv"
    files = {role: str(out / leaf) for role, leaf in roles.items()}
    for role, file_path in files.items():
        if role not in {"summary", "sources_csv", "text_manifest"}:
            Path(file_path).write_bytes(b"inert report body for " + role.encode())
    _csv(Path(files["sources_csv"]), ["原始路径", "文档ID", "来源URL"],
         [str(snapshot), source_hash, "urn:owned"])
    _csv(Path(files["text_manifest"]), ["文档ID", "TXT路径", "TXT字节数", "TXT_SHA256"],
         [source_hash, str(text), len(text_data), _sha(text_data)])
    summary = {
        "project_id": _PROJECT,
        "files": files,
        "sha256": {role: _sha(Path(path).read_bytes()) for role, path in files.items() if role != "summary"},
    }
    Path(files["summary"]).write_text(json.dumps(summary), encoding="utf-8")
    return stage, sources, summary


def _inventory(path):
    return {p.relative_to(path).as_posix(): p.read_bytes()
            for p in path.rglob("*") if p.is_file()}


def test_confirmed_rejects_misnamed_role_at_publish_and_reopen(tmp_path, monkeypatch):
    candidate = Path(__file__).resolve().parents[1] / "plugins/document-workbench/1.1.0"
    prefix = "omnicrawler_docs"
    saved = {name: sys.modules.pop(name) for name in list(sys.modules)
             if name == prefix or name.startswith(prefix + ".")}
    monkeypatch.syspath_prepend(str(candidate))
    try:
        from omnicrawler_docs.pdfx import confirmed_generation as generation

        owned = tmp_path.resolve()
        config = SimpleNamespace(path=owned / "project.yaml")
        config.path.write_bytes(b"qa: inert")
        digest = _sha(config.path.read_bytes())
        root = owned / "confirmed-v1"
        with generation._lock(root):
            a, sources, summary = _stage(root, "a" * 32)
            assert generation._publish(config, root, a, None, digest, sources, summary, "owned-initial", None) == a.name
            current = generation._current(root, config)
            assert current[1] == a
            old_pointer = (root / "current.json").read_bytes()
            old_files = _inventory(a)

            b, b_sources, b_summary = _stage(root, "b" * 32, rename_result=True)
            renamed = Path(b_summary["files"]["results_csv"])
            assert _sha(renamed.read_bytes()) == b_summary["sha256"]["results_csv"]
            with pytest.raises(ValueError, match="确认模式需要完整"):
                generation._publish(config, root, b, current, digest, b_sources, b_summary, "owned-renamed", None)
            assert (root / "current.json").read_bytes() == old_pointer and _inventory(a) == old_files

            # Model a preexisting, internally consistent wrong role receipt.
            # Exercise the shared reader without ever replacing the real A pointer.
            manifest = {
                "schema": 1, "generation": b.name, "project_id": _PROJECT,
                "config_sha256": digest, "project_config_path": str(config.path),
                "database": "snapshot.sqlite3", "summary": "output/summary.json", "output": "output",
                "sources": b_sources,
                "files": {name: {"size": len(data), "sha256": _sha(data)}
                          for name, data in _inventory(b).items()},
            }
            manifest_bytes = json.dumps(manifest).encode()
            (b / "manifest.json").write_bytes(manifest_bytes)
            b_pointer = {"schema": 1, "generation": b.name, "project_id": _PROJECT,
                         "manifest_sha256": _sha(manifest_bytes)}
            with pytest.raises(ValueError, match="确认模式需要完整"):
                generation._read_generation(root, config, b_pointer)
            assert (root / "current.json").read_bytes() == old_pointer and _inventory(a) == old_files
    finally:
        for name in list(sys.modules):
            if name == prefix or name.startswith(prefix + "."):
                del sys.modules[name]
        sys.modules.update(saved)
