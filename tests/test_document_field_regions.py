"""Guard matched word boxes for extracted document-workbench field values."""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import yaml


def test_native_field_region_is_recorded_next_to_value(tmp_path):
    market = Path(__file__).resolve().parents[1]
    candidate = market / "candidates/plugins/document-workbench/1.1.0"
    sys.path.insert(0, str(candidate))
    from omnicrawler_docs.pdfx.cli import main as pdfx

    from reportlab.pdfgen.canvas import Canvas

    source = tmp_path / "sample.pdf"
    canvas = Canvas(str(source), invariant=1)
    canvas.drawString(50, 700, "Invoice: QA-2026-0008")
    canvas.save()
    inputs = tmp_path / "in"
    inputs.mkdir()
    (inputs / "sample.pdf").write_bytes(source.read_bytes())
    work = tmp_path / "work"
    config = tmp_path / "project.yaml"
    config.write_text(yaml.safe_dump({
        "template_version": 1,
        "project_name": "field-regions",
        "input_dir": str(inputs),
        "work_dir": str(work),
        "output_dir": str(tmp_path / "out"),
        "database": str(work / "pipeline.sqlite3"),
        "ocr": {"backend": "none"},
        "fields": [{
            "name": "invoice", "label": "Invoice", "type": "text", "source": "content",
            "required": True, "patterns": [r"Invoice:\s*(?P<value>QA-2026-[0-9]{4})"],
        }],
    }), encoding="utf-8")
    for stage in ("ingest", "parse", "extract", "export"):
        pdfx(["--config", str(config), stage])

    with sqlite3.connect(work / "pipeline.sqlite3") as db:
        db.row_factory = sqlite3.Row
        row = db.execute(
            "SELECT fv.raw_value,fv.normalized_value,fv.page_no,fr.region_json "
            "FROM field_values fv JOIN field_regions fr USING(record_id,field_name)"
        ).fetchone()
    assert row is not None
    assert row["raw_value"] == row["normalized_value"] == "QA-2026-0008"
    assert row["page_no"] == 1
    region = json.loads(row["region_json"])
    assert region["status"] == "matched"
    box = region["matches"][0]["boxes"][0]
    assert len(box) == 4 and box[0] < box[2] and box[1] < box[3]
