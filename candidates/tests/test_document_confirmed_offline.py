"""No ambient settings in the unsigned, explicit native-text confirmation flow."""

from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from test_document_confirmed_generation import (
    decision,
    extract,
    file_state,
    independent_read,
    receipt,
    review,
)

pytest_plugins = ("test_document_confirmed_generation",)


def test_preflight_and_real_extract_review_use_the_same_offline_config(
    workbench, settings_calls
):
    from omnicrawler_docs.pdfx.confirmed_generation import (
        confirmed_project_input,
        confirmed_status,
    )

    call, config, pdf, stock = workbench
    marker = call.__globals__["DOCUMENT_CONFIRMED_CONFIG_VERSION"]
    assert type(marker) is int and marker == 1
    assert call.__globals__["DOCUMENT_OPERATIONS_VERSION"] == 3
    before = file_state(pdf.parent.parent)
    loaded = call("pdf.load_config", {"config_path": config, "confirmed": True})
    assert loaded.confirmed_rules_only is True
    assert loaded.input_dir == confirmed_project_input(config) == pdf.parent
    assert confirmed_status(config) == {"status": "not_confirmed"}
    assert file_state(pdf.parent.parent) == before and not stock.parent.exists()
    created = extract(workbench)
    path, generation, _ = receipt(workbench)
    assert created["confirmed_generation"] == generation["generation"]
    accepted = review(workbench, created["confirmed_generation"], decision(path))
    assert accepted["result"]["accepted"] == 1
    assert confirmed_status(config)["generation"] == accepted["confirmed_generation"]
    independent_read(receipt(workbench)[0], "1401", reviewed=True)
    assert settings_calls == [] and not stock.exists()


@pytest.mark.parametrize(
    "update",
    [
        {"project_name": "${OC_FIXTURE_LABEL:-QA}"},
        {"work_dir": "derived/${OC_FIXTURE_DIRECTORY}"},
        {"validation": {"note": "secret://fixture-only"}},
        {"llm": {"provider": "openai_compatible"}},
        {"llm": {"provider": "disabled", "model": "fixture-only"}},
        {"ocr": {"backend": "auto"}},
        {"ocr": {"backend": None}},
        {"ocr": {"component": "fixture-only"}},
        {"normalization": {"entity_master_csv": "fixture-only.txt"}},
    ],
)
def test_unresolved_or_incompatible_never_falls_back(
    workbench, settings_calls, update, capsys
):
    from omnicrawler_docs.pdfx.confirmed_generation import confirmed_project_input

    call, config, _, stock = workbench
    project = Path(config)
    raw = yaml.safe_load(project.read_bytes())
    project.write_text(yaml.safe_dump({**raw, **update}), encoding="utf-8")
    before = file_state(project.parent)
    with pytest.raises(ValueError):
        confirmed_project_input(config)
    assert (
        call("pdf.load_config", {"config_path": config, "confirmed": True})["ok"]
        is False
    )
    assert extract(workbench)["ok"] is False
    assert review(workbench, "f" * 32, "unused.csv")["ok"] is False
    with pytest.raises(SystemExit) as refused:
        call("pdf.cli", {"argv": ["status", "--confirmed", "--config", config]})
    assert refused.value.code == 1
    assert "fixture-only" not in capsys.readouterr().err
    assert settings_calls == [] and file_state(project.parent) == before
    assert not stock.parent.exists()


def test_ambiguous_yaml_is_never_echoed_or_activated(workbench, settings_calls, capsys):
    call, config, _, stock = workbench
    project = Path(config)
    original = project.read_text(encoding="utf-8")
    for extra in (
        "llm: {provider: disabled}",
        "more: &x [fixture-only]\nagain: *x",
        'more: "secret\\x3a//fixture-only"',
        "more: [fixture-only",
    ):
        project.write_text(original + "\n" + extra + "\n", encoding="utf-8")
        denied = call("pdf.load_config", {"config_path": config, "confirmed": True})
        assert denied["ok"] is False
        assert "fixture-only" not in str(denied) + capsys.readouterr().err
    assert settings_calls == [] and not stock.parent.exists()


def test_missing_legacy_template_path_does_not_open_builtin(workbench, settings_calls):
    from omnicrawler_docs.pdfx.confirmed_generation import confirmed_project_input
    from omnicrawler_docs.pdfx.templates import (
        LEGACY_DEFAULT_PDF_TEMPLATE,
        resolve_pdf_project_config,
    )

    call, config, _, stock = workbench
    missing = Path(config).parent / LEGACY_DEFAULT_PDF_TEMPLATE
    assert not missing.exists()
    assert resolve_pdf_project_config(missing).is_file()  # legacy fallback is available
    with pytest.raises(FileNotFoundError):
        confirmed_project_input(missing)
    result = call("pdf.load_config", {"config_path": str(missing), "confirmed": True})
    assert result["ok"] is False
    assert result["error"]["message"].startswith("FileNotFoundError:")
    assert settings_calls == [] and not stock.parent.exists()


def test_invalid_or_misplaced_flags_cannot_select_legacy(workbench, settings_calls):
    call, config, _, stock = workbench
    for operation, payload in (
        ("pdf.load_config", {"confirmed": "true"}),
        ("pdf.load_config", {"confirmed": 1}),
        ("pdf.load_config", {"confirm_generation": True}),
        ("pdf.extract", {"args": [config], "kwargs": {"confirm_generation": "true"}}),
        ("pdf.extract", {"args": [config], "kwargs": {"confirmed": True}}),
        ("pdf.apply_review", {"confirm_generation": 1}),
    ):
        assert call(operation, {"config_path": config, **payload})["ok"] is False
    for cmd in ("status", "export", "apply-review"):
        argv = [cmd, "--conf", "--config", config]
        if cmd == "apply-review":
            argv.extend(["--file", "unused.csv", "--generation", "f" * 32])
        with pytest.raises(SystemExit) as refused:
            call("pdf.cli", {"argv": argv})
        assert refused.value.code == 2
    assert settings_calls == [] and not stock.parent.exists()


def test_literal_default_without_ai_sections_and_ordinary_compatibility(
    workbench, monkeypatch
):
    from omnicrawler_docs.pdfx import config as reader

    call, config, _, stock = workbench
    project = Path(config)
    raw = yaml.safe_load(project.read_bytes())
    raw.pop("ocr")
    raw.pop("llm")
    project.write_text(yaml.safe_dump(raw), encoding="utf-8")
    called = []
    monkeypatch.setattr(reader, "bridge_pdfx_llm_env", lambda root: called.append(1))
    monkeypatch.setattr(
        reader, "os", SimpleNamespace(environ={"OC_FIXTURE_LABEL": "legacy-label"})
    )
    assert call(
        "pdf.load_config", {"config_path": config, "confirmed": True}
    ).confirmed_rules_only
    assert not called
    raw["project_name"] = "${OC_FIXTURE_LABEL}"
    project.write_text(yaml.safe_dump(raw), encoding="utf-8")
    for options in ({}, {"confirmed": False}):
        normal = call("pdf.load_config", {"config_path": config, **options})
        assert normal.project_name == "legacy-label" and not normal.confirmed_rules_only
    assert called == [1, 1] and not stock.parent.exists()
