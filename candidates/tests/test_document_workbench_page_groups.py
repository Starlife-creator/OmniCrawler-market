"""Run through the host's verified, installed native PDF entry. No PDF/record doubles."""
import csv
import hashlib
import sqlite3

import pytest
import yaml
from openpyxl import load_workbook
from reportlab.pdfgen.canvas import Canvas

from test_document_workbench_candidate import signed_pdf, _config  # noqa: F401


def _make(proj, lines, *, ranges=None, digest=None):
    config = _config(proj)
    doc = proj / "input" / "COMBINED-X999.pdf"
    pdf = Canvas(str(doc), invariant=1)
    for line in lines:
        pdf.drawString(40, 720, line)
        pdf.drawString(40, 699, "Digital fixture, review each physical page independently.")
        pdf.showPage()
    pdf.save()
    key = digest or hashlib.sha256(doc.read_bytes()).hexdigest()
    raw = yaml.safe_load(config.read_bytes())
    raw["fields"] = [
        {"name": "invoice", "label": "Invoice", "patterns": [r"Invoice: (?P<value>INV-[0-9]+)"], "required": True},
        {"name": "order", "label": "Order", "patterns": [r"PO: (?P<value>PO-[0-9]+)"]},
        {"name": "file_label", "label": "FileMark", "source": "filename", "patterns": [r"(?P<value>X999)"]},
    ]
    # An explicit group must not disappear just because top-N retrieval is one.
    raw["retrieval"] = {"top_pages": 1, "neighbor_pages": 0} if ranges is not None else {"top_pages": 3}
    if ranges is not None:
        raw["extraction"] = {"record_grouping": {"mode": "page_groups", "documents": {key: ranges}}}
    config.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return config, key


def _run(config, cmd="run"):
    from omnicrawler.cli._main import main
    return main(["pdf", "--config", str(config), cmd])


def _read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _snapshot(proj):
    return {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in (proj/"out").iterdir() if f.is_file()}


def test_explicit_ranges_keep_csv_xlsx_and_database_in_agreement(signed_pdf):
    proj, _, _, _ = signed_pdf
    cfg, _ = _make(proj, ["Invoice: INV-101", "Continuation: amount on next line", "Invoice: INV-202 | PO: PO-9"],
                   ranges=[[1, 2], [3, 3]])
    _run(cfg)
    rows = _read(proj/"out/results.csv")
    assert [(r["Invoice"], r["Invoice_页码"], r["Order"], r["Order_页码"]) for r in rows] == [
        ("INV-101", "1", "", ""), ("INV-202", "3", "PO-9", "3")]
    assert [r["FileMark"] for r in rows] == ["", ""]
    assert [(r["页组序号"],r["页组起始页"],r["页组结束页"]) for r in rows] == [("1","1","2"),("2","3","3")]
    with sqlite3.connect(proj/"work/pipeline.sqlite3") as db:
        assert db.execute("select group_index,first_page,last_page from record_page_groups order by group_index").fetchall() == [(1,1,2),(2,3,3)]
        assert db.execute("select count(*) from errors").fetchone()[0]==0
    report = next((proj/"out").glob("*.xlsx"))
    wb = load_workbook(report, read_only=True, data_only=True)
    try:
        values = list(wb["抽取结果"].values)
        excel = [dict(zip(values[0], row)) for row in values[1:]]
        assert [(r["Invoice"],str(r["页组起始页"]),str(r["页组结束页"])) for r in excel] == [("INV-101","1","2"),("INV-202","3","3")]
    finally:
        wb.close()
    _run(cfg)
    assert [r["记录ID"] for r in _read(proj/"out/results.csv")] == [r["记录ID"] for r in rows]


def test_multi_page_single_invoice_legacy_and_explicit(signed_pdf):
    proj, _, _, _ = signed_pdf
    cfg, _ = _make(proj, ["Invoice: INV-101", "Continued | PO: PO-2"], ranges=[[1,2]])
    _run(cfg)
    row, = _read(proj/"out/results.csv")
    assert (row["Invoice"],row["Order"],row["Order_页码"]) == ("INV-101","PO-2","2")
    raw = yaml.safe_load(cfg.read_bytes())
    raw["extraction"].pop("record_grouping")
    raw["retrieval"]={"top_pages":3}
    cfg.write_text(yaml.safe_dump(raw))
    _run(cfg)
    row, = _read(proj/"out/results.csv")
    assert row["Order"]=="PO-2" and "页组序号" not in row


def test_legacy_default_exposes_competing_evidence(signed_pdf):
    proj, _, _, _ = signed_pdf
    cfg, _ = _make(proj, ["Invoice: INV-101", "Invoice: INV-202"])
    _run(cfg)
    row, = _read(proj/"out/results.csv")
    assert row["Invoice"]=="INV-101" and row["复核状态"]=="needs_review" and row["校验状态"]=="warning"
    assert "未自动拆分" in row["校验信息"] and "invoice" in row["校验信息"]


@pytest.mark.parametrize("ranges", [[[1,1],[1,2]], [[1,1],[3,3]], [[1,True]], [[2,1]]])
def test_reject_illegal_group_definition_before_outputs(signed_pdf, ranges):
    proj, _, _, _ = signed_pdf
    cfg, _ = _make(proj, ["Invoice: INV-101","Invoice: INV-202"], ranges=ranges)
    with pytest.raises(SystemExit) as failure:
        _run(cfg)
    assert failure.value.code == 1
    assert not (proj/"out/results.csv").exists()


@pytest.mark.parametrize("bad", ["partial", "stale_digest", "conflicting"])
def test_invalid_rerun_preserves_previous_exports_and_fails_adapter(signed_pdf, bad):
    proj, _, _, facade = signed_pdf
    cfg, key = _make(proj, ["Invoice: INV-101","Invoice: INV-202"], ranges=[[1,1],[2,2]])
    _run(cfg)
    before = _snapshot(proj)
    raw = yaml.safe_load(cfg.read_bytes())
    plans = raw["extraction"]["record_grouping"]
    if bad == "partial":
        plans["documents"]={key:[[1,1]]}
    elif bad == "conflicting":
        plans["documents"]={key:[[1,2]]}
    else:
        plans["documents"]={"f"*64:[[1,1],[2,2]]}
    cfg.write_text(yaml.safe_dump(raw))
    with pytest.raises(SystemExit) as fail:
        _run(cfg)
    assert fail.value.code==1 and _snapshot(proj)==before
    answer=facade.run_operation("processor.process", {"config_path":str(cfg)})
    assert not answer["ok"] and answer["result"]["extract"]["failed"]==1
    with pytest.raises(SystemExit):
        _run(cfg, "export")
    assert _snapshot(proj)==before


def test_no_guessed_or_partial_rows_when_one_group_contains_no_fields(signed_pdf):
    proj, _, _, _ = signed_pdf
    cfg, _ = _make(proj, ["Invoice: INV-101","A page with no configured field"], ranges=[[1,1],[2,2]])
    with pytest.raises(SystemExit):
        _run(cfg)
    assert not (proj/"out/results.csv").exists()
    with sqlite3.connect(proj/"work/pipeline.sqlite3") as db:
        assert db.execute("select count(*) from records").fetchone()==(0,)
        assert "未找到任何页内字段" in db.execute("select message from errors where stage='extract'").fetchone()[0]

def test_same_page_conflicts_cannot_be_split_by_a_page_range(signed_pdf):
    proj, _, _, _ = signed_pdf
    cfg, _ = _make(proj, ["Invoice: INV-101; Invoice: INV-202"], ranges=[[1,1]])
    with pytest.raises(SystemExit):
        _run(cfg)
    assert not (proj/"out/results.csv").exists()
    with sqlite3.connect(proj/"work/pipeline.sqlite3") as db:
        assert "出现不同值" in db.execute("select message from errors where stage='extract'").fetchone()[0]


def test_retains_review_and_old_exports_when_group_plan_changes(signed_pdf):
    proj, _, _, _ = signed_pdf
    cfg, key = _make(proj, ["Invoice: INV-101", "Continued | PO: PO-9"], ranges=[[1,2]])
    _run(cfg)
    original = _snapshot(proj)
    with sqlite3.connect(proj/"work/pipeline.sqlite3") as db:
        db.execute("update records set review_status='human_accepted'")
    raw = yaml.safe_load(cfg.read_bytes())
    raw["extraction"]["record_grouping"]["documents"] = {key:[[1,1],[2,2]]}
    cfg.write_text(yaml.safe_dump(raw))
    with pytest.raises(SystemExit):
        _run(cfg)
    assert _snapshot(proj)==original
    with sqlite3.connect(proj/"work/pipeline.sqlite3") as db:
        assert db.execute("select review_status from records").fetchall()==[("human_accepted",)]
    raw["extraction"]={}
    cfg.write_text(yaml.safe_dump(raw))
    with pytest.raises(SystemExit):
        _run(cfg,"export")
    assert _snapshot(proj)==original


def test_pending_ocr_does_not_become_a_complete_page_group(signed_pdf):
    proj, _, _, _ = signed_pdf
    cfg, _ = _make(proj, ["Invoice: INV-101"], ranges=[[1,1]])
    raw=yaml.safe_load(cfg.read_bytes())
    raw["parser"]={"min_native_chars":1000000}
    raw["ocr"]={"backend":"none"}
    cfg.write_text(yaml.safe_dump(raw))
    with pytest.raises(SystemExit):
        _run(cfg)
    assert not (proj/"out/results.csv").exists()
