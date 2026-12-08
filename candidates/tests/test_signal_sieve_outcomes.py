"""Offline sample contracts for unsigned 0.4.2; no network, packages, or cached inputs."""
from __future__ import annotations

import base64
import json
import runpy
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/signal-sieve/0.4.2/plugin.py"
SOURCE = runpy.run_path(str(PLUGIN))
HANDLE = SOURCE["handle"]
PROSE = "The observatory recorded two independent measurements. Both observers kept their original notes."


def extract(html, *, options=None, **extra):
    raw = html.encode()
    payload = {"result": {"final_url": "https://fixture.invalid/a", "body_bytes": len(raw),
                          "content_type": "text/html", "body_b64": base64.b64encode(raw).decode()},
               "options": options or {}, "extraction_diagnostic_version": 1}
    return HANDLE("extractor.process", {**payload, **extra})


@pytest.mark.parametrize("markup", [
    "<body>{}</body>", "<body class='vector-feature-main-menu-pinned-enabled'>{}</body>",
    "<div class='naval-history'>{}</div>", "<div class='shareholder-report'>{}</div>",
    "<div><aside>{noise}</aside>{}</div>", "<div><div class='site-sidebar'>{noise}</div>{}</div>",
])
def test_real_article_is_not_blanket_rejected(markup):
    content = markup.format("<article><p>" + PROSE + "</p></article>", noise="side reading. " * 20)
    result = extract(content)
    row, = result["records"]
    assert row["record_type"] == "clean_article"
    assert row["data"]["text"] == PROSE
    assert "extraction_diagnostic" not in result


@pytest.mark.parametrize(("html", "reason", "count"), [
    ("", "empty_response", 0), ("<nav>Home</nav>", "no_candidate_blocks", 0),
    ("<p>Hi</p>", "below_density_threshold", 1),
    ("<div class='sidebar'><p>Sidebar choice.</p> Tail.</div>", "all_candidates_noise", 2),
])
def test_clean_nonmatch_is_a_bounded_receipt_not_a_row(html, reason, count):
    for options in ({}, {"emit_diagnostics": True}):
        result = extract(html, options=options)
        assert result["records"] == [] and result["requests"] == []
        assert result["extraction_diagnostic"] == {"reason": reason, "candidate_blocks": count, "accepted_blocks": 0}
    with pytest.raises(ValueError, match=f"article_not_extracted: {reason}"):
        extract(html, options={"require_article": True})
    with pytest.raises(ValueError, match=f"article_not_extracted: {reason}"):
        extract(html, extraction_diagnostic_version=None)  # legacy host cannot surface receipts


@pytest.mark.parametrize("result", [
    {"body_bytes": 10}, {"body_b64": None}, {"body_b64": "not%base64"},
    {"body_b64": "", "body_bytes": 1}, {"body_b64": "", "body_bytes": False},
])
def test_bad_inputs_are_not_an_empty_business_result(result):
    with pytest.raises(ValueError, match="invalid_response_payload"):
        extract("", result=result)


@pytest.mark.parametrize("mode", ["precision", "balanced", "recall"])
def test_published_bilingual_gold_corpus_and_transformer_are_preserved(mode):
    root = Path(__file__).resolve().parents[2]
    gold = root / "plugins/signal-sieve/versions/0.4.1/tests/fixtures/quality_samples.json"
    samples = json.loads(gold.read_text(encoding="utf-8"))
    assert len(samples) >= 4
    for sample in samples:
        result = SOURCE["extract_html"](sample["html"], mode=mode)
        assert result["text"] == sample["gold"], sample["name"]
        if not sample["high_quality_allowed"]:
            assert result["confidence"] < 0.75
    value = HANDLE("transformer.transform", {"record": {"data": {"id": "example", "html": "<nav>Home</nav>"}}})
    assert value["data"]["id"] == "example"
    assert value["data"]["extracted"]["diagnostics"]["reason"] == "no_block_met_density_threshold"
