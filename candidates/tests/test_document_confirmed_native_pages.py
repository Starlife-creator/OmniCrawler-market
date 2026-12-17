"""Confirm only the existing parser's native-page decisions; real local PDFs."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
import yaml
from test_document_confirmed_generation import (
    extract,
    file_state,
    independent_read,
    receipt,
)

pytest_plugins = ("test_document_confirmed_generation",)


def _write_pdf(path, kind):
    from PIL import Image
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas

    canvas = Canvas(str(path), invariant=1)
    if kind == "mixed":
        canvas.drawString(
            60, 700, "Digital first page. Original native invoice QA-1402 and REF-1402."
        )
        canvas.showPage()
    if kind in {"image", "mixed", "header_over_image"}:
        image = Image.new("RGB", (100, 120), color=(230, 230, 230))
        canvas.drawImage(ImageReader(image), 25, 25, width=560, height=710)
    if kind == "header_over_image":
        canvas.drawString(
            60,
            760,
            "A long native page heading with invoice QA-1402 and reference REF-1402",
        )
    if kind == "short_header":
        canvas.drawString(60, 740, "QA-1402")
    canvas.showPage()
    canvas.save()


def _read_pages(db):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        return conn.execute(
            "SELECT p.page_no,p.parse_method,p.ocr_status,p.needs_ocr,p.native_text "
            "FROM pages p JOIN documents d USING(doc_id) WHERE d.active=1 ORDER BY p.page_no"
        ).fetchall()


@pytest.mark.parametrize(
    ("kind", "ocr_flags"),
    [
        ("image", [1]),
        ("short_header", [1]),
        ("header_over_image", [1]),
        ("mixed", [0, 1]),
        ("blank_loose_config", [0]),
    ],
)
def test_non_native_batches_cannot_replace_a_even_if_legacy_exports(
    workbench, kind, ocr_flags
):
    call, config_path, pdf, legacy_db = workbench
    if kind == "blank_loose_config":
        config = Path(config_path)
        yaml_data = yaml.safe_load(config.read_bytes())
        yaml_data["parser"] = {"min_native_chars": 0, "max_garbled_ratio": 1.0}
        config.write_text(yaml.safe_dump(yaml_data), encoding="utf8")

    created = extract(workbench, host_run_id="approved-A")
    path_a, manifest_a, pointer_a = receipt(workbench)
    assert created["confirmed_generation"] == manifest_a["generation"]
    original = file_state(path_a)
    independent_read(path_a, "1401", reviewed=False)
    _write_pdf(pdf, kind)

    # Exercise stock native processing to witness the true persisted parser
    # decisions (and the real TXT headers old behavior could still produce).
    legacy = call(
        "pdf.extract",
        {"args": [config_path], "kwargs": {"run_ocr": False, "workers": 1}},
    )
    assert "export" in legacy and "confirmed_generation" not in legacy, legacy
    rows = _read_pages(legacy_db)
    assert [row[3] for row in rows] == ocr_flags
    assert [(row[1], row[2]) for row in rows] == [
        ("native", "pending" if flag else "not_needed") for flag in ocr_flags
    ]
    if kind == "header_over_image":
        assert "QA-1402" in rows[0][4] and len(rows[0][4]) > 40
    if kind in {"image", "blank_loose_config"}:
        assert not rows[0][4].strip()
    sidecar = Path(legacy["export"]["files"]["pages_jsonl"])
    assert len(
        list(map(json.loads, sidecar.read_text(encoding="utf8").splitlines()))
    ) == len(ocr_flags)
    (text_file,) = sidecar.parent.joinpath("text").glob("*.txt")
    assert "第1页" in text_file.read_text(encoding="utf8")

    denied = extract(workbench, host_run_id="unconfirmed-B")
    assert (
        denied.get("ok") is False and "未确认本批交付" in denied["error"]["message"]
    ), denied
    assert "confirmed_generation" not in denied
    assert receipt(workbench)[1:] == (manifest_a, pointer_a)
    assert file_state(path_a) == original
    independent_read(path_a, "1401", reviewed=False)


def test_existing_parser_can_explicitly_accept_short_native_content(workbench):
    _, config_path, pdf, _ = workbench
    config = Path(config_path)
    yaml_data = yaml.safe_load(config.read_bytes())
    yaml_data["parser"] = {"min_native_chars": 1}
    config.write_text(yaml.safe_dump(yaml_data), encoding="utf8")
    _write_pdf(pdf, "short_header")
    opened = extract(workbench, host_run_id="explicit-short-native")
    path, current, _ = receipt(workbench)
    assert opened["confirmed_generation"] == current["generation"]
    assert _read_pages(path / "snapshot.sqlite3") == [
        (1, "native", "not_needed", 0, "QA-1402")
    ]
    independent_read(path, "1402", reviewed=False)


def test_readable_digital_page_need_not_have_a_matching_business_record(workbench):
    from reportlab.pdfgen.canvas import Canvas

    _, _, pdf, _ = workbench
    canvas = Canvas(str(pdf), invariant=1)
    canvas.drawString(
        60,
        700,
        "This complete readable document has a narrative with no matching invoice fields.",
    )
    canvas.showPage()
    canvas.save()
    result = extract(workbench)
    path, manifest, _ = receipt(workbench)
    assert result["confirmed_generation"] == manifest["generation"]
    assert result["extract"]["no_data"] == 1 and result["export"]["records"] == 0
    assert _read_pages(path / "snapshot.sqlite3")[0][1:4] == ("native", "not_needed", 0)
    assert "complete readable document" in next(
        (path / "output/text").glob("*.txt")
    ).read_text(encoding="utf8")


def test_one_pending_source_blocks_batch_with_an_eligible_second_source(workbench):
    call, config_path, pdf, _ = workbench
    extract(workbench)
    approved, prior, pointer = receipt(workbench)
    before = file_state(approved)
    scan = pdf.with_name("second-scan.pdf")
    _write_pdf(scan, "image")
    selected = [
        {"file_path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
        for p in (pdf, scan)
    ]
    mixed = call(
        "pdf.extract",
        {
            "args": [config_path],
            "kwargs": {
                "confirm_generation": True,
                "run_ocr": False,
                "workers": 1,
                "selected_sources": selected,
            },
        },
    )
    assert mixed.get("ok") is False and "未确认本批交付" in mixed["error"]["message"], (
        mixed
    )
    assert receipt(workbench)[1:] == (prior, pointer)
    assert file_state(approved) == before
