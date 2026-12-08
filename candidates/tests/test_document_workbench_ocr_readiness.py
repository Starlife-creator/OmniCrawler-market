"""Doctor uses the task's selected OCR backend; no model download or recognition."""
import json

import pytest

from test_document_workbench_candidate import _config, signed_pdf  # noqa: F401 -- shared strict signed fixture


@pytest.mark.parametrize("cache_exists", [False, True])
def test_strict_paddle_doctor_missing_cache_exits_unsuccessfully(signed_pdf, tmp_path, monkeypatch, capsys, cache_exists):
    from omnicrawler.cli._main import main
    proj, _, _, _ = signed_pdf
    cache = tmp_path / "paddle-empty"
    if cache_exists:
        cache.mkdir()
    monkeypatch.setenv("PADDLE_PDX_CACHE_HOME", str(cache))
    conf = _config(proj, "paddle")
    with pytest.raises(SystemExit) as exc:
        main(["pdf", "--config", str(conf), "doctor"])
    assert exc.value.code == 1
    result = json.loads(capsys.readouterr().out)["result"]["ocr_runtime"]
    assert result["available"] is False and result["model_files_present"] is False
    assert result["recognition_verified"] is False and not (proj / "out").exists()
    if cache_exists:
        assert {"PP-OCRv5_server_det", "PP-OCRv5_server_rec"} <= set(result["missing_models"])
    assert not list(tmp_path.rglob("inference.pdiparams"))


def test_strict_tesseract_doctor_rejects_empty_explicit_language_file(signed_pdf, tmp_path, monkeypatch, capsys):
    from omnicrawler.cli._main import main
    proj, _, _, _ = signed_pdf
    data = tmp_path / "tessdata"
    data.mkdir()
    (data / "chi_sim.traineddata").touch()
    monkeypatch.setenv("TESSDATA_PREFIX", str(data))
    conf = _config(proj, "tesseract", lang="chi_sim")
    with pytest.raises(SystemExit) as exc:
        main(["pdf", "--config", str(conf), "doctor"])
    assert exc.value.code == 1
    result = json.loads(capsys.readouterr().out)["result"]["ocr_runtime"]
    assert result["available"] is False and result["missing_languages"] == ["chi_sim"]
    assert result["language_files_checked"] and result["recognition_verified"] is False
    assert not (proj / "out").exists()


@pytest.mark.parametrize("kind,workers", [("none", 1), ("none", 2), ("auto", 1), ("auto", 2),
                                           ("explicit_missing", 1), ("explicit_missing", 2), ("explicit_no_engine", 2),
                                           ("pool_failure", 2)])
def test_selected_pages_and_sqlite_status_agree_on_failures_and_deliberate_skips(
        signed_pdf, monkeypatch, kind, workers):
    proj, _, _, facade = signed_pdf
    config_path = _config(proj, "none" if kind == "none" else "tesseract")
    facade.require_document()
    from omnicrawler_docs.pdfx import ocr
    from omnicrawler_docs.pdfx.config import load_config
    from omnicrawler_docs.pdfx.database import Database

    cfg = load_config(config_path)
    monkeypatch.setattr(ocr, "adaptive_ocr_workers", lambda value: value)
    def decide(*_args, **_kwargs):
        if kind == "auto":
            ocr.mark_auto_unavailable(cfg, "synthetic missing engine")
        if kind in {"explicit_missing", "pool_failure"}:
            raise RuntimeError("synthetic backend not installed")
        return None
    monkeypatch.setattr(ocr, "create_backend", decide)
    monkeypatch.setattr(ocr, "preflight_backend", (lambda _: True) if kind == "pool_failure" else decide)
    if kind == "pool_failure":
        monkeypatch.setattr(ocr.concurrent.futures, "ProcessPoolExecutor", decide)
    with Database(proj / "test-readiness.sqlite3") as db:
        db.execute("INSERT INTO documents(doc_id,sha256,primary_path,filename,size_bytes,created_at,updated_at) "
                   "VALUES ('one','hash','test.pdf','test.pdf',1,'now','now')")
        for n in (1, 2):
            db.execute("INSERT INTO pages(doc_id,page_no,needs_ocr,ocr_status,updated_at) "
                       "VALUES ('one',?,1,'pending','now')", (n,))
        result = ocr.ocr_stage(cfg, db, ocr_workers=workers)
        assert result["selected"] == 2 and result["recognized"] == 0
        assert (result["failed"], result["skipped"]) == ((0, 2) if kind == "none" else (2, 0))
        status = "skipped" if kind == "none" else "failed"
        assert [r["ocr_status"] for r in db.fetchall("SELECT ocr_status FROM pages ORDER BY page_no")] == [status] * 2
        assert db.fetchone("SELECT COUNT(*) AS n FROM errors")["n"] == (0 if kind == "none" else 2)
