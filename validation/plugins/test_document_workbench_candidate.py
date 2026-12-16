"""Real document-workbench 1.1.0, synthetic PDFs, disposable host test identity only."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import os
import shutil
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_review_blank_clear_missing_columns_and_rule_drift(project, tmp_path):
    facade, config, source = project
    a, b = source / "A.pdf", source / "B.pdf"
    _pdf(a, 41)
    _pdf(b, 42)
    hashes = [_digest(a), _digest(b)]
    processing = facade.run_pdf_processing(config, run_ocr=False)
    assert processing["ingest"]["found"] == 2 and "extract" not in processing
    export = facade.run_pdf_extraction(config, auto_prepare=False)["export"]
    rows = _rows(export["files"]["review_csv"])
    assert len(rows) == 2
    partial = dict(rows[0])
    del partial["Invoice"]
    with pytest.raises(ValueError, match="列名"):
        _apply(facade, config, _review(tmp_path / "missing.csv", [partial]))
    with pytest.raises(ValueError, match="页码"):
        _apply(facade, config, _review(tmp_path / "page.csv", [{**rows[0], "Invoice_页码": "1.9"}]))
    sheet = _review(tmp_path / "decisions.csv", [
        {**rows[0], "Invoice": ""}, {**rows[1], "Invoice": "[清空]"},
    ])
    original = config.read_bytes()
    config.write_bytes(original.replace(b"QA-2026", b"ZZ-2026"))
    with pytest.raises(ValueError):
        _apply(facade, config, sheet)
    config.write_bytes(original)
    assert _apply(facade, config, sheet)["accepted"] == 2
    assert _apply(facade, config, sheet)["unchanged"] == 2
    conf = facade.load_pdf_config(config)
    with facade.require_document().open_pdf_database(conf.database) as db:
        assert db.fetchone("SELECT COUNT(*) FROM review_receipts")[0] == 2
        values = [r[0] for r in db.iter_rows(
            "SELECT normalized_value FROM field_values WHERE field_name='number'"
        )]
        assert len(values) == 2 and None in values and rows[0]["Invoice"] in values
    assert [_digest(a), _digest(b)] == hashes



def test_window_batch_ownership(project, monkeypatch, tmp_path):
    import time

    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent
    from PySide6.QtWidgets import QApplication

    from omnicrawler.core import runtime_paths

    facade, template, source = project
    monkeypatch.setattr(runtime_paths, "portable_data_root", lambda: tmp_path / "portable")
    monkeypatch.setenv("PDFX_LLM_PROVIDER", "disabled")
    app = QApplication.instance() or QApplication([])
    view = facade.pdf_views().DocumentWorkbenchView
    monkeypatch.setattr(view, "_confirm_pdf_ai_egress", lambda self: False)
    monkeypatch.setattr(view, "_inject_pdf_llm_env", lambda self: None)
    left, right = view(), view()

    def wait(predicate):
        deadline = time.monotonic() + 30
        while not predicate():
            app.processEvents()
            time.sleep(0.01)
            assert time.monotonic() < deadline
        app.processEvents()

    def drop(window, *paths):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        event = QDropEvent(QPointF(), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        window.dropEvent(event)
        assert event.isAccepted()
        wait(lambda: window._scan_worker is None)
        assert window._state == "ready", window._scan_status.text()

    def execute(window, *, cancel=False):
        window._ocr_checkbox.setChecked(False)
        window._template_combo.addItem("QA", str(template))
        window._template_combo.setCurrentIndex(window._template_combo.count() - 1)
        window._execute()
        assert window._state == "running"
        if cancel:
            window._cancel()
        wait(lambda: not window._worker.isRunning() and window._state != "running")
        return Path(window._temp_dir)

    a, b, c = (source / name for name in ("A.pdf", "B.pdf", "C.pdf"))
    for i, path in enumerate((a, b, c), 1):
        _pdf(path, i)
    drop(left, a)
    first = execute(left)
    old = {p: _digest(p) for p in (first / "output").rglob("*") if p.is_file()}
    assert old, left._stage_label.text()
    drop(left, b)
    digest = _digest(b)
    drop(right, c)
    _pdf(b, 4)
    second, third = execute(left), execute(right)
    for folder, number in [(first, 1), (second, 2), (third, 3)]:
        receipt = json.loads((folder / "batch.json").read_text(encoding="utf-8"))
        assert receipt["status"] == "completed"
        assert receipt["summary_sha256"] == _digest(folder / "output" / "summary.json")
        assert receipt["config_sha256"] == _digest(folder / "project.yaml")
        content = [p.read_text(encoding="utf-8-sig") for p in (folder / "output").rglob("*.csv")]
        assert {n for n in range(1, 5) if any(f"QA-2026-{n:04}" in t for t in content)} == {number}
    assert len({first, second, third}) == 3
    assert _digest(left._pdf_files[0]) == digest != _digest(b)
    assert all(_digest(path) == value for path, value in old.items())
    drop(left, source)
    left._dir_input.setText(str(tmp_path))
    left._execute()
    assert left._state != "running"
    left._dir_input.setText(str(source))
    _pdf(a, 5)
    failed = execute(left)
    assert left._state != "done"
    assert json.loads((failed / "batch.json").read_text(encoding="utf-8"))["status"] == "failed"
    assert not list((failed / "output").rglob("*.csv"))
    drop(left, source)
    cancelled = execute(left, cancel=True)
    assert json.loads((cancelled / "batch.json").read_text(encoding="utf-8"))["status"] == "cancelled"
    assert not list((cancelled / "output").rglob("*.csv"))
    assert left._cancel_btn.isEnabled()
    assert "已取消" in left._result_text.toPlainText()
    assert "处理失败" not in left._result_text.toPlainText()
    retry = execute(left)
    assert retry != cancelled
    assert json.loads((retry / "batch.json").read_text(encoding="utf-8"))["status"] == "completed"
    assert not list((cancelled / "output").rglob("*.csv"))
    drop(left, c)
    left._template_combo.addItem("missing", str(tmp_path / "missing.yaml"))
    left._template_combo.setCurrentIndex(left._template_combo.count() - 1)
    left._execute()
    assert left._state == "idle"
    rejected = Path(left._temp_dir)
    assert json.loads((rejected / "batch.json").read_text(encoding="utf-8"))["stage"] == "configuration"
    assert execute(left) != rejected and left._state == "done"
    other = tmp_path / "A.pdf"
    _pdf(other, 6)
    drop(left, a, other)
    assert len(left._pdf_files) == 2
    both = execute(left)
    receipt = json.loads((both / "batch.json").read_text(encoding="utf-8"))
    assert receipt["status"] == "completed"
    assert {s["sha256"] for s in receipt["sources"]} == {_digest(a), _digest(other)}
    assert all(_digest(path) == value for path, value in old.items())
    left.close()
    right.close()


def test_explicit_stage_rejection_stops_before_export(project, monkeypatch):
    facade, config, source = project
    _pdf(source / "valid.pdf", 17)
    _run(facade, config)
    import sys

    service = sys.modules["omnicrawler_docs.pdfx.service"]
    old = config.parent / "out" / "summary.json"
    before = _digest(old)
    stages = []
    cancelled = facade.run_pdf_extraction(
        config, run_ocr=False, callback=lambda stage, info: stages.append(stage),
        should_stop=lambda: "export_started" in stages,
    )
    assert cancelled["cancelled"] and "export" not in stages
    assert _digest(old) == before
    with monkeypatch.context() as scoped:
        scoped.setattr(service, "export_text_stage", lambda *args: {"ok": False, "error": "text QA"})
        result = facade.run_pdf_extraction(config, run_ocr=False)
        assert result["stopped"] and "export" not in result
        assert service.stage_failure(result) == "text QA"
        assert _digest(old) == before
    monkeypatch.setattr(service, "extraction_stage", lambda *args, **kwargs: {"ok": False, "error": "QA"})
    result = facade.run_pdf_extraction(config, run_ocr=False)
    assert service.stage_failure(result) == "QA"
    assert result["stopped"] and not result["export"]["published"]
    assert _digest(old) == before



@pytest.fixture
def project(tmp_path, monkeypatch):
    """Explicitly opt into host integration with OMNI_TEST_HOST_ROOT=<host checkout>."""
    host = os.environ.get("OMNI_TEST_HOST_ROOT")
    if not host:
        pytest.skip("Set OMNI_TEST_HOST_ROOT to test this source candidate with the matching host")
    host = Path(host).resolve()
    monkeypatch.syspath_prepend(str(host / "src"))
    fixture = host / "tests/integration/pdf/test_native_pdf_main_records.py"
    spec = importlib.util.spec_from_file_location("_workbench_install_fixture", fixture)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("OMNI_TEST_MARKET_ROOT", str(ROOT))
    monkeypatch.setenv("OMNI_TEST_PDF_CANDIDATE", "1.1.0")
    with closing(module.signed_workbench.__wrapped__(tmp_path, monkeypatch)) as installation:
        next(installation)
        plugin = next((tmp_path / "plugins_installed").rglob("plugin.py"))
        monkeypatch.setenv("OMNICRAWL_PDF_PLUGIN_DIR", str(plugin.parent))
        import yaml

        from omnicrawler.services import document_facade

        source = tmp_path / "input"
        source.mkdir()
        config = tmp_path / "doc.yaml"
        config.write_text(yaml.safe_dump({
            "project_name": "binding-test", "input_dir": str(source), "work_dir": str(tmp_path / "work"),
            "output_dir": str(tmp_path / "out"), "ocr": {"backend": "none"},
            "fields": [
                {"name": "number", "label": "Invoice", "type": "text", "required": True,
                 "patterns": [r"(?P<value>QA-2026-[0-9]{4})"]},
                {"name": "reference", "label": "Reference", "type": "text", "required": True,
                 "patterns": [r"(?P<value>REF-[0-9]+)"]},
            ],
        }), encoding="utf-8")
        yield document_facade, config, source


def _pdf(path, number):
    from reportlab.pdfgen.canvas import Canvas

    document = Canvas(str(path), invariant=1)
    document.drawString(40, 650, f"Invoice QA-2026-{number:04}, sufficient native text for a complete invoice.")
    document.showPage()
    document.save()


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _source(path, key=None):
    return {"file_path": str(path), "sha256": _digest(path),
            "source_url": f"https://fixture.invalid/{key}" if key else ""}


def _rows(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _review(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow({**row, "复核决定": "确认", "Reference": "REF-4321"})
    return path


def _apply(facade, config, sheet):
    conf = facade.load_pdf_config(config)
    with facade.require_document().open_pdf_database(conf.database) as db:
        return facade.apply_pdf_review(conf, db, sheet)


def _run(facade, config, selected=None):
    result = facade.run_pdf_extraction(config, workers=1, selected_sources=selected)
    assert not result.get("failed") and not result.get("stopped"), result
    assert not result["export"].get("failed"), result
    return result["export"]


def test_links_aligned_to_primary_path_and_complete_current_map(project):
    facade, config, root = project
    a, b, c = root / "A.pdf", root / "B.pdf", root / "C.pdf"
    _pdf(a, 8)
    shutil.copyfile(a, b)
    _pdf(c, 9)
    selected = [_source(a), _source(b, "b1"), _source(b, "b2"), _source(c, "c")]
    result = _run(facade, config, selected)
    files = result["files"]
    assert set(files) == {"summary", "excel", "results_csv", "review_csv", "long_csv", "documents_csv",
                          "errors_csv", "sources_csv", "pages_jsonl", "text_manifest"}
    assert json.loads(Path(files["summary"]).read_text(encoding="utf-8")) == result
    assert result["sha256"] == {name: _digest(path) for name, path in files.items() if name != "summary"}
    assert (result["sources"], result["documents"], result["records"], result["pages"]) == (4, 2, 2, 2)
    bindings = _rows(files["sources_csv"])
    assert [(r["原始路径"], r["来源URL"], r["文档ID"]) for r in bindings] == [
        (s["file_path"], s["source_url"], s["sha256"]) for s in selected
    ]
    assert len({r["来源观察ID"] for r in bindings}) == 4
    pages = [json.loads(line) for line in Path(files["pages_jsonl"]).read_text(encoding="utf-8").splitlines()]
    assert [(p["source_path"], p["source_url"]) for p in pages] == [(str(a), None), (str(c), selected[3]["source_url"])]
    texts = _rows(files["text_manifest"])
    assert [row["来源URL"] for row in texts] == ["", selected[3]["source_url"]]
    for row in texts:
        text = Path(row["TXT路径"])
        assert row["TXT_SHA256"] == _digest(text)
        assert int(row["TXT字节数"]) == text.stat().st_size
    # No directory scan or previous output should supplement a narrower selection.
    narrower = _run(facade, config, selected[1:3])
    assert (narrower["sources"], narrower["documents"], narrower["pages"]) == (2, 1, 1)
    assert [r["原始路径"] for r in _rows(files["sources_csv"])] == [str(b), str(b)]
    assert [r["来源URL"] for r in _rows(files["text_manifest"])] == [selected[1]["source_url"]]
    assert _rows(files["text_manifest"])[0]["TXT路径"] != texts[1]["TXT路径"]
    standalone = facade.run_pdf_extraction(config, workers=1, auto_prepare=False)
    assert "text_manifest" not in standalone["export"]["files"]
    assert "pages_jsonl" not in standalone["export"]["files"]
    assert standalone["export"]["sources"] == 2
    with pytest.raises(ValueError, match="摄取"):
        facade.run_pdf_extraction(config, auto_prepare=False, selected_sources=selected)


def test_stale_secondary_and_aba_rejected_unchanged_sheet_idempotent(project, tmp_path):
    facade, config, root = project
    a, b, c = root / "A.pdf", root / "B.pdf", root / "C.pdf"
    _pdf(a, 8)
    shutil.copyfile(a, b)
    _pdf(c, 9)
    selected = [_source(a, "a"), _source(b, "b"), _source(c, "c")]
    files = _run(facade, config, selected)["files"]
    ab, unrelated = _rows(files["review_csv"])
    batch = _review(tmp_path / "batch.csv", [unrelated, ab])
    old = _review(tmp_path / "old.csv", [ab])
    _pdf(b, 10)
    with pytest.raises(ValueError, match="换版"):
        _apply(facade, config, batch)
    conf = facade.load_pdf_config(config)
    with facade.require_document().open_pdf_database(conf.database) as db:
        assert db.fetchone("SELECT COUNT(*) FROM review_receipts")[0] == 0
        assert db.fetchone("SELECT COUNT(*) FROM records WHERE review_status='needs_review'")[0] == 2
    _run(facade, config, [selected[0], _source(b, "b"), selected[2]])
    with pytest.raises(ValueError, match="变更"):
        _apply(facade, config, old)
    shutil.copyfile(a, b)
    _run(facade, config, selected)
    with pytest.raises(ValueError, match="变更"):
        _apply(facade, config, old)
    refreshed, same = _rows(files["review_csv"])
    assert refreshed["复核版本"] != ab["复核版本"]
    assert same["复核版本"] == unrelated["复核版本"]
    fresh = _review(tmp_path / "fresh.csv", [refreshed, unrelated])
    _run(facade, config, selected)
    assert _apply(facade, config, fresh)["accepted"] == 2
    assert _apply(facade, config, fresh)["unchanged"] == 2
    _run(facade, config, [selected[0], _source(b, "different-url"), selected[2]])
    with pytest.raises(ValueError, match="已裁决"):
        _apply(facade, config, fresh)
    with facade.require_document().open_pdf_database(conf.database) as db:
        assert db.fetchone("SELECT COUNT(*) FROM review_receipts")[0] == 2
        assert db.fetchone("SELECT COUNT(*) FROM field_values WHERE normalized_value='REF-4321'")[0] == 2


def test_local_manifest_aliases_and_interrupted_selection(project, tmp_path):
    facade, config, root = project
    folder = root / "nested"
    folder.mkdir()
    a, b = root / "A.pdf", folder / "A.pdf"
    _pdf(a, 8)
    _pdf(b, 9)
    sources = [_source(b, "one"), _source(b, "two")]
    (root / "source_manifest.jsonl").write_text(
        "".join(json.dumps(item) + "\n" for item in sources), encoding="utf-8",
    )
    result = _run(facade, config)
    assert result["sources"] == 3
    assert [(r["原始路径"], r["来源URL"]) for r in _rows(result["files"]["sources_csv"])] == [
        (str(a), ""), (str(b), sources[0]["source_url"]), (str(b), sources[1]["source_url"]),
    ]
    original = _review(tmp_path / "review.csv", _rows(result["files"]["review_csv"]))
    failed = facade.run_pdf_processing(config, workers=1, selected_sources=[
        _source(a, "rebind"), {**_source(b), "sha256": "0" * 64},
    ])
    assert failed["ingest"]["failed"] and failed["stopped"]
    conf = facade.load_pdf_config(config)
    with facade.require_document().open_pdf_database(conf.database) as db:
        assert db.fetchone("SELECT COUNT(*) FROM active_sources")[0] == 3
        assert db.fetchone("SELECT COUNT(*) FROM source_observations")[0] == 3
    assert _apply(facade, config, original)["accepted"] == 2


def test_empty_selection_never_falls_back_to_historical_docs(project, tmp_path):
    facade, config, root = project
    source = root / "A.pdf"
    _pdf(source, 8)
    selected = [_source(source, "current")]
    original = _run(facade, config, selected)
    old = _review(tmp_path / "old.csv", _rows(original["files"]["review_csv"]))
    previous = {name: _digest(path) for name, path in original["files"].items()}
    empty = facade.run_pdf_extraction(config, workers=1, selected_sources=[])
    assert empty["processing"]["ingest"]["found"] == 0
    assert empty["stopped"] and not empty["cancelled"]
    assert empty["processing"]["failed"] and "未选择可处理的 PDF" in empty["processing"]["error"]
    assert "export" not in empty
    assert previous == {name: _digest(path) for name, path in original["files"].items()}
    with pytest.raises(ValueError, match="当前批次"):
        _apply(facade, config, old)
    conf = facade.load_pdf_config(config)
    with facade.require_document().open_pdf_database(conf.database) as db:
        assert db.fetchone("SELECT COUNT(*) FROM active_documents")[0] == 0
        assert db.fetchone("SELECT COUNT(*) FROM active_sources")[0] == 0
        assert db.fetchone("SELECT COUNT(*) FROM active_records")[0] == 0
        assert db.fetchone("SELECT COUNT(*) FROM source_observations")[0] == 1
        assert db.fetchone("SELECT COUNT(*) FROM records")[0] == 1
    _run(facade, config, selected)
    with pytest.raises(ValueError, match="变更"):
        _apply(facade, config, old)


def test_xlsx_identity_and_source_receipt_after_url_only_change(project, tmp_path):
    from openpyxl import load_workbook

    facade, config, root = project
    source = root / "A.pdf"
    _pdf(source, 8)
    original = _run(facade, config, [_source(source, "a"), _source(source, "b")])

    def fill(name):
        path = tmp_path / name
        with closing(load_workbook(original["files"]["excel"])) as workbook:
            sheet = workbook["人工复核队列"]
            headers = [cell.value for cell in sheet[1]]
            sheet.cell(2, headers.index("复核决定") + 1, "确认")
            sheet.cell(2, headers.index("Reference") + 1, "REF-9012")
            workbook.save(path)
        return path

    old = fill("old.xlsx")
    current = _run(facade, config, [_source(source, "a"), _source(source, "changed")])
    with pytest.raises(ValueError, match="变更"):
        _apply(facade, config, old)
    sheet = fill("fresh.xlsx")
    assert _apply(facade, config, sheet)["accepted"] == 1
    assert _apply(facade, config, sheet)["unchanged"] == 1
    conf = facade.load_pdf_config(config)
    with facade.require_document().open_pdf_database(conf.database) as db:
        receipt = db.fetchone("SELECT before_json FROM review_receipts")
        expected_ids = [int(r["来源观察ID"]) for r in _rows(current["files"]["sources_csv"])]
        assert json.loads(receipt["before_json"])["source_observation_ids"] == expected_ids
        assert db.fetchone("SELECT COUNT(*) FROM field_values WHERE normalized_value='REF-9012'")[0] == 1


def test_upgrade_does_not_activate_all_historical_links(project):
    import sqlite3

    facade, config, root = project
    a, b = root / "A.pdf", root / "B.pdf"
    _pdf(a, 8)
    shutil.copyfile(a, b)
    _run(facade, config, [_source(a, "a"), _source(b, "old")])
    _run(facade, config, [_source(b, "current")])
    conf = facade.load_pdf_config(config)
    # Recreate the previous candidate's column set on the disposable test DB.
    with closing(sqlite3.connect(conf.database)) as conn:
        conn.execute("DROP INDEX idx_active_sources")
        conn.execute("ALTER TABLE source_observations DROP COLUMN active")
        conn.execute("ALTER TABLE review_receipts DROP COLUMN input_revision")
        conn.commit()
    for _ in range(2):
        with facade.require_document().open_pdf_database(conf.database) as db:
            assert db.fetchone("SELECT COUNT(*) FROM source_observations")[0] == 3
            rows = db.fetchall("SELECT source_path, source_url FROM active_sources")
            assert [tuple(r) for r in rows] == [(str(b), "https://fixture.invalid/current")]
    result = _run(facade, config, [_source(b, "current")])
    assert (result["documents"], result["records"], result["sources"]) == (1, 1, 1)
