"""Actual unsigned plugin entry, generated PDFs only."""

import csv
import hashlib
import importlib.util
import socket
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
import yaml


@pytest.fixture
def workbench(tmp_path, monkeypatch):
    from reportlab.pdfgen.canvas import Canvas

    def offline(*args, **kwargs):
        pytest.fail("no network in local workbench test")

    for owner, method in [
        (socket, "getaddrinfo"),
        (socket.socket, "connect"),
        (socket.socket, "connect_ex"),
    ]:
        monkeypatch.setattr(owner, method, offline)
    monkeypatch.chdir(tmp_path)
    for env in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(env, str(tmp_path))
    monkeypatch.setenv("PDFX_LLM_PROVIDER", "disabled")
    base = Path(__file__).resolve().parents[1] / "plugins/document-workbench/1.1.0"
    monkeypatch.syspath_prepend(str(base))
    spec = importlib.util.spec_from_file_location("local_workbench_candidate", base / "plugin.py")
    candidate = importlib.util.module_from_spec(spec)
    directory = tmp_path / "input"
    directory.mkdir()
    pdf = directory / "one.pdf"
    canvas = Canvas(str(pdf), invariant=1)
    canvas.drawString(50, 710, "Digital local invoice: QA-1401. Reference REF-1401 from this page.")
    canvas.save()
    config = tmp_path / "project.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "project_name": "owned",
                "input_dir": str(directory),
                "work_dir": str(tmp_path / "work"),
                "output_dir": str(tmp_path / "out"),
                "ocr": {"backend": "none"},
                "llm": {"provider": "disabled"},
                "fields": [
                    {
                        "name": "invoice",
                        "label": "invoice",
                        "type": "text",
                        "required": True,
                        "patterns": [r"(?P<value>QA-[0-9]+)"],
                    },
                    {
                        "name": "reference",
                        "label": "reference",
                        "type": "text",
                        "required": True,
                        "patterns": [r"Manual (?P<value>REF-[0-9]+)"],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    # Never let CPython's import cache substitute another installed or tested version.
    def belongs(name):
        return name == "omnicrawler_docs" or name.startswith("omnicrawler_docs.")

    saved = {name: sys.modules.pop(name) for name in list(sys.modules) if belongs(name)}
    try:
        spec.loader.exec_module(candidate)
        yield candidate.run_operation, str(config), pdf, tmp_path / "work/pipeline.sqlite3"
    finally:
        for name in list(sys.modules):
            if belongs(name):
                del sys.modules[name]
        sys.modules.update(saved)


@pytest.fixture
def settings_calls(workbench, monkeypatch):
    """Use inert counters, never look up local settings, even on a regression."""
    from omnicrawler_docs.compat import ai_env
    from omnicrawler_docs.pdfx import config, dependencies, extraction

    calls = []

    def record(name):
        def count(*args, **kwargs):
            calls.append(name)
            return {}

        return count

    for target, names in (
        (config, ("bridge_pdfx_llm_env",)),
        (ai_env, ("bridge_pdfx_llm_env", "load_ai_env", "parse_env_file", "_resolve_env_secret")),
        (dependencies, ("_file_identity", "_tessdata_identities", "_paddle_model_identities")),
        (extraction, ("create_llm_client",)),
    ):
        for name in names:
            monkeypatch.setattr(target, name, record(name))

    def expansion(value):
        calls.append("_expand_env")
        return value

    monkeypatch.setattr(config, "_expand_env", expansion)
    return calls


def pdf_bytes(pdf, code):
    from reportlab.pdfgen.canvas import Canvas

    canvas = Canvas(str(pdf), invariant=1)
    canvas.drawString(50, 710, f"Digital local invoice: QA-{code}. Reference REF-{code} from this page.")
    canvas.save()


def extract(workbench, code=None, call_options=None, **extra):
    call, config, pdf, _ = workbench
    if code is not None:
        pdf_bytes(pdf, code)
    return call(
        "pdf.extract",
        {
            "args": [config],
            "kwargs": {
                "run_ocr": False,
                "workers": 1,
                "confirm_generation": True,
                "selected_sources": [
                    {
                        "file_path": str(pdf),
                        "sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
                        "source_url": "urn:owned",
                    }
                ],
                **(call_options or {}),
                **extra,
            },
        },
    )


def test_first_generation_returns_a_confirmed_identifier(workbench):
    result = extract(workbench)
    assert result.get("confirmed_generation"), result


def receipt(workbench, verify=True):
    import json

    _, _, pdf, _ = workbench
    root = pdf.parent.parent / "work" / "confirmed-v1"
    pointer_raw = (root / "current.json").read_bytes()
    pointer = json.loads(pointer_raw)
    path = root / "generations" / pointer["generation"]
    manifest_raw = (path / "manifest.json").read_bytes()
    assert hashlib.sha256(manifest_raw).hexdigest() == pointer["manifest_sha256"]
    manifest = json.loads(manifest_raw)
    assert manifest["project_id"] == pointer["project_id"]
    assert manifest["generation"] == pointer["generation"]
    if verify:
        manifest_files = manifest["files"]
        assert {p.relative_to(path).as_posix() for p in path.rglob("*") if p.is_file()} == {
            *manifest_files,
            "manifest.json",
        }
        for name, proof in manifest_files.items():
            data = (path / name).read_bytes()
            assert len(data) == proof["size"] and hashlib.sha256(data).hexdigest() == proof["sha256"]
        for src in manifest["sources"]:
            assert manifest_files[src["snapshot"]]["sha256"] == src["sha256"]
    return path, manifest, pointer_raw


def file_state(path):
    return {
        p.relative_to(path).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
        for p in path.rglob("*")
        if p.is_file()
    }


def independent_read(path, expected, reviewed):
    import json

    from openpyxl import load_workbook

    def csv_rows(name):
        with (path / "output" / name).open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream))

    (result,) = csv_rows("results.csv")
    assert result["invoice"] == f"QA-{expected}"
    assert result["复核状态"] == ("human_accepted" if reviewed else "needs_review")
    assert len(csv_rows("review_queue.csv")) == (0 if reviewed else 1)
    assert not csv_rows("errors.csv")
    assert len(csv_rows("documents.csv")) == 1
    (text,) = csv_rows("text_manifest.csv")
    txt = Path(text["TXT路径"]).read_bytes()
    assert Path(text["TXT路径"]).parent.parent == path / "output"
    assert hashlib.sha256(txt).hexdigest() == text["TXT_SHA256"]
    assert f"QA-{expected}".encode() in txt
    (page,) = map(json.loads, (path / "output" / "pages.jsonl").read_text(encoding="utf-8").splitlines())
    assert f"QA-{expected}" in page["text"] and page["doc_id"] == text["文档ID"]
    with closing(load_workbook(path / "output" / "extraction_results.xlsx", read_only=True)) as book:
        headers, data = tuple(book["抽取结果"].values)
        assert data[headers.index("invoice")] == f"QA-{expected}"
    snapshot = path / "snapshot.sqlite3"
    with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as con:
        assert con.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        assert con.execute(
            "SELECT normalized_value FROM field_values WHERE field_name='invoice'"
        ).fetchone() == (f"QA-{expected}",)
        assert con.execute("SELECT COUNT(*) FROM review_receipts").fetchone() == (int(reviewed),)
        if reviewed:
            assert con.execute(
                "SELECT COUNT(*) FROM review_receipts r JOIN source_observations s "
                "ON json_extract(r.before_json,'$.source_observation_ids[0]')=s.id "
                "WHERE r.doc_id=s.doc_id AND s.active=1"
            ).fetchone() == (1,)


def decision(path, name="review.csv"):
    source = path / "output" / "review_queue.csv"
    with source.open(encoding="utf-8-sig", newline="") as stream:
        (row,) = csv.DictReader(stream)
    row["复核决定"] = "accept"
    row["复核备注"] = "Real local test decision"
    row["reference"] = "MANUAL-1401"
    review = path.parents[2] / name
    with review.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    return review


def review(workbench, generation, sheet):
    call, config, _, _ = workbench
    return call(
        "pdf.apply_review",
        {
            "config_path": config,
            "review_path": str(sheet),
            "confirm_generation": True,
            "expected_generation": generation,
        },
    )


@pytest.mark.parametrize("stage", ["ingest", "export_started", "text_export", "export"])
def test_cancelled_b_keeps_a_files_database_and_actual_review(workbench, stage):
    a = extract(workbench, host_run_id="owned-A")
    path_a, manifest_a, original_pointer = receipt(workbench)
    id_a = a["confirmed_generation"]
    assert manifest_a["generation"] == id_a and manifest_a["host_run_id"] == "owned-A"
    old = file_state(path_a)
    independent_read(path_a, "1401", reviewed=False)
    worksheet = decision(path_a)
    events = []

    def callback(name, value):
        events.append(name)

    b = extract(
        workbench,
        "1402",
        callback=callback,
        should_stop=lambda: stage in events,
        host_run_id="owned-B",
    )
    assert stage in events and b == {"stopped": True, "cancelled": True}
    actual, same, pointer = receipt(workbench)
    assert actual == path_a and same == manifest_a and pointer == original_pointer
    assert old == file_state(path_a)
    finished = review(workbench, id_a, worksheet)
    assert finished["ok"] and finished["result"]["accepted"] == 1, finished
    confirmed_review, approved, _ = receipt(workbench)
    assert approved["previous_generation"] == id_a and approved["host_run_id"] is None
    assert approved["project_id"] == manifest_a["project_id"]
    assert approved["sources"] == manifest_a["sources"]  # Original B at the user's path does not move A.
    assert old == file_state(path_a)
    independent_read(confirmed_review, "1401", reviewed=True)
    repeated = review(workbench, approved["generation"], worksheet)
    assert (
        repeated["result"]["unchanged"] == 1 and repeated["confirmed_generation"] == approved["generation"]
    )
    assert receipt(workbench)[0] == confirmed_review


@pytest.mark.parametrize("new_code", ["1401", "1402"])
def test_successful_b_is_exact_and_never_applies_a_sheet(workbench, new_code):
    a = extract(workbench, host_run_id="owned-A")
    path_a, manifest_a, original_pointer = receipt(workbench)
    old = file_state(path_a)
    a_sheet = decision(path_a, "review-a.csv")
    b = extract(workbench, new_code, host_run_id="owned-B")
    path_b, manifest_b, same_ptr = receipt(workbench)
    assert b["confirmed_generation"] == manifest_b["generation"] != a["confirmed_generation"]
    assert manifest_a["project_id"] == manifest_b["project_id"]
    assert manifest_b["previous_generation"] == manifest_a["generation"]
    assert manifest_b["host_run_id"] == "owned-B" and same_ptr != original_pointer
    independent_read(path_b, new_code, reviewed=False)
    before = file_state(path_b)
    declined = review(workbench, manifest_a["generation"], a_sheet)
    assert declined["ok"] is False and "当前确认代" in declined["error"]["message"]
    declined = review(workbench, manifest_b["generation"], a_sheet)
    assert declined["ok"] is False and "复核" in declined["error"]["message"]
    assert path_b == receipt(workbench)[0] and before == file_state(path_b) and old == file_state(path_a)
    confirmed = review(workbench, manifest_b["generation"], decision(path_b, "review-b.csv"))
    assert confirmed["result"]["accepted"] == 1, confirmed
    independent_read(receipt(workbench)[0], new_code, reviewed=True)


def test_parent_lease_blocks_reentry_and_keeps_unconfirmed_results_private(workbench):
    a = extract(workbench)
    path, _, pointer = receipt(workbench)
    old = file_state(path)
    sheet = decision(path)
    failed = []

    def try_review(stage, data):
        if stage == "export":
            failed.append(review(workbench, a["confirmed_generation"], sheet))

    result = extract(workbench, "1402", callback=try_review, should_stop=lambda: bool(failed))
    assert result["cancelled"]
    (refusal,) = failed
    assert refusal["ok"] is False and "另一代" in refusal["error"]["message"], refusal
    assert receipt(workbench)[2] == pointer and file_state(path) == old


def test_bad_source_keeps_pointer_and_stock_runs_untouched(workbench):
    call, config, pdf, stock_db = workbench
    a = extract(workbench)
    path, _, pointer = receipt(workbench)
    old = file_state(path)
    result = extract(workbench, selected_sources=[{"file_path": str(pdf), "sha256": "0" * 64}])
    assert result["ok"] is False and "来源摘要" in result["error"]["message"], result
    assert not stock_db.exists()
    stock = call("pdf.extract", {"args": [config], "kwargs": {"run_ocr": False, "workers": 1}})
    assert stock["export"]["records"] == 1 and "confirmed_generation" not in stock
    assert stock_db.is_file()
    assert receipt(workbench)[2] == pointer and path.name == a["confirmed_generation"]
    assert old == file_state(path)


def test_real_worker_exit_does_not_activate_a_prepared_b(workbench):
    import json
    import subprocess

    read_a = extract(workbench)
    path_a, a, pointer = receipt(workbench)
    before = file_state(path_a)
    sheet = decision(path_a)
    _, config, pdf, _ = workbench
    pdf_bytes(pdf, "1402")
    selected = [
        {
            "file_path": str(pdf),
            "sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
            "source_url": "urn:owned",
        }
    ]
    # Kill only this disposable Python child, at the real workbench export event.
    program = """import json, os, sys
sys.path.insert(0,sys.argv[1])
import plugin
def after_export(stage, result):
    if stage == "export":
        os._exit(71)
print(plugin.run_operation('pdf.extract', {"args":[sys.argv[2]], "kwargs":{
    "confirm_generation":True, "run_ocr":False, "workers":1,
    "selected_sources":json.loads(sys.argv[3]), "callback":after_export,
}}))
"""
    base = Path(__file__).resolve().parents[1] / "plugins/document-workbench/1.1.0"
    stopped = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-c", program, str(base), config, json.dumps(selected)],
        check=False,
        timeout=30,
        capture_output=True,
    )
    assert stopped.returncode == 71, stopped.stderr.decode(errors="replace")
    assert receipt(workbench)[1:] == (a, pointer) and before == file_state(path_a)
    reopened = review(workbench, read_a["confirmed_generation"], sheet)
    assert reopened["result"]["accepted"] == 1, reopened
    independent_read(receipt(workbench)[0], "1401", reviewed=True)


def test_cannot_reassign_shared_workdir_to_another_configuration(workbench):
    import shutil

    call, config, pdf, _ = workbench
    extract(workbench)
    path, _, pointer = receipt(workbench)
    other_config = Path(config).with_name("unrelated.yaml")
    shutil.copyfile(config, other_config)
    refusal = call(
        "pdf.extract",
        {
            "args": [str(other_config)],
            "kwargs": {
                "confirm_generation": True,
                "run_ocr": False,
                "workers": 1,
                "selected_sources": [
                    {
                        "file_path": str(pdf),
                        "sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
                    }
                ],
            },
        },
    )
    assert refusal["ok"] is False and "项目或代次" in refusal["error"]["message"]
    assert receipt(workbench)[0] == path and receipt(workbench)[2] == pointer


def test_cannot_confirm_when_text_leaf_fails_readback(workbench):
    a = extract(workbench)
    path, _, previous = receipt(workbench)
    files = file_state(path)

    def missing_text(stage, result):
        if stage == "text_export":
            with Path(result["manifest"]).open(encoding="utf-8-sig", newline="") as stream:
                (row,) = csv.DictReader(stream)
            # Affect only a file owned by the attempted B generation.
            leaf = Path(row["TXT路径"])
            assert leaf.parent.parent != path / "output"
            leaf.write_text("owned QA test: a staged leaf after production must not pass")

    stopped = extract(workbench, "1402", callback=missing_text)
    assert stopped["ok"] is False and "正文回读" in stopped["error"]["message"], stopped
    assert receipt(workbench)[2] == previous and receipt(workbench)[0].name == a["confirmed_generation"]
    assert files == file_state(path)


def test_saved_current_identity_change_is_not_overwritten(workbench):
    extract(workbench, host_run_id="fixture-A")
    path, a, pointer = receipt(workbench)
    old = file_state(path)
    current = path.parents[1] / "current.json"
    touched = []

    def save_same_confirmation_with_different_bytes():
        if not touched and any(p.parent != path for p in path.parent.glob("*/manifest.json")):
            current.write_bytes(pointer + b"\n")
            touched.append(True)
        return False

    result = extract(
        workbench, "1402", host_run_id="fixture-B", should_stop=save_same_confirmation_with_different_bytes
    )
    assert touched and result.get("ok") is False and "当前确认" in result["error"]["message"]
    assert receipt(workbench)[1:] == (a, pointer + b"\n") and old == file_state(path)


def test_pending_generation_cannot_add_an_empty_extra_branch(workbench):
    extract(workbench, host_run_id="fixture-A")
    path, a, pointer = receipt(workbench)
    old = file_state(path)
    touched = []

    def add_normal_unrelated_directory(name, result):
        if name == "export":
            target = Path(result["files"]["summary"]).parent.parent / "side-folder"
            target.mkdir()
            touched.append(target)

    result = extract(workbench, "1402", host_run_id="fixture-B", callback=add_normal_unrelated_directory)
    assert len(touched) == 1 and result.get("ok") is False and "确认件不完整" in result["error"]["message"]
    assert receipt(workbench)[1:] == (a, pointer) and old == file_state(path)


def test_final_poll_cannot_change_bytes_of_a_declared_artifact(workbench):
    extract(workbench, host_run_id="fixture-A")
    path, a, pointer = receipt(workbench)
    old = file_state(path)
    touched = []

    def accidental_edit_after_manifest():
        pending = [p for p in path.parent.glob("*/manifest.json") if p.parent != path]
        if pending and not touched:
            leaf = pending[0].parent / "output" / "results.csv"
            data = leaf.read_bytes()
            assert b"QA-1402" in data
            leaf.write_bytes(data.replace(b"QA-1402", b"QA-1403"))
            touched.append(True)
        return False

    result = extract(workbench, "1402", host_run_id="fixture-B", should_stop=accidental_edit_after_manifest)
    assert touched and result.get("ok") is False and "确认件不完整" in result["error"]["message"]
    assert receipt(workbench)[1:] == (a, pointer) and old == file_state(path)


@pytest.mark.parametrize("failure", ["cancel", "review_error", "pointer_changed", "hold_unavailable"])
def test_only_owned_unpublished_stage_moves_to_private_hold(workbench, monkeypatch, failure):
    from omnicrawler_docs.pdfx import confirmed_generation as generation

    extract(workbench)
    original, manifest, pointer = receipt(workbench)
    old = file_state(original)
    root = original.parents[1]
    held = root / "held-unconfirmed"
    unrelated = original.parent / ("f" * 32)
    unrelated.mkdir()
    (unrelated / "keep").write_bytes(b"unrelated owned QA fixture")
    before = {p.name for p in original.parent.iterdir()}
    if failure == "hold_unavailable":
        held.write_bytes(b"preexisting owned QA fixture")
    events = []

    def stop_after_input(stage, value):
        if stage == "ingest":
            events.append(stage)
            if failure == "pointer_changed":
                (root / "current.json").write_bytes(pointer + b"\n")

    if failure == "review_error":
        def reject_publish(*args, **kwargs):
            raise ValueError("owned QA review failure before publish")

        monkeypatch.setattr(generation, "_publish", reject_publish)
        failed = review(workbench, manifest["generation"], decision(original))
        assert failed["ok"] is False
        assert "owned QA review failure before publish" in failed["error"]["message"]
    else:
        stopped = extract(
            workbench, "1402", callback=stop_after_input, should_stop=lambda: bool(events)
        )
        assert events and stopped == {"stopped": True, "cancelled": True}

    assert file_state(original) == old
    assert (unrelated / "keep").read_bytes() == b"unrelated owned QA fixture"
    assert receipt(workbench)[2] == pointer + (b"\n" if failure == "pointer_changed" else b"")
    after = {p.name for p in original.parent.iterdir()}
    if failure in {"pointer_changed", "hold_unavailable"}:
        assert len(after - before) == 1 and before <= after
        if failure == "hold_unavailable":
            assert held.read_bytes() == b"preexisting owned QA fixture"
        else:
            assert not held.exists()
    else:
        assert after == before, "unconfirmed stage remained under generations"
        (moved_input,) = held.glob("generation-*/*/inputs/*/*.pdf")
        assert moved_input.read_bytes() == (
            workbench[2].read_bytes() if failure == "cancel"
            else next((original / "inputs").glob("*/*.pdf")).read_bytes()
        )
