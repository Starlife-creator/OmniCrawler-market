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
