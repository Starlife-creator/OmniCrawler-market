# SPDX-License-Identifier: MIT
"""Measure the offline discovery pages in a real layout engine, without installing a browser."""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from generate_discovery_page import build_site


def _probe_dom(file: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    for name in ("google-chrome", "chromium", "chromium-browser"):
        exe = shutil.which(name)
        if (
            exe
            and subprocess.run(
                [exe, "--version"], capture_output=True, timeout=5, check=False
            ).returncode
            == 0
        ):
            return subprocess.run(
                [
                    exe,
                    "--headless",
                    "--disable-background-networking",
                    "--disable-component-update",
                    f"--user-data-dir={file.parent / 'profile'}",
                    "--dump-dom",
                    file.as_uri(),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
                timeout=30,
            ).stdout

    # The desktop development environment may provide Qt's embedded Chromium instead.
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    qt_web = pytest.importorskip(
        "PySide6.QtWebEngineCore", reason="requires local Chrome or Qt WebEngine"
    )
    from PySide6.QtCore import QEvent, QEventLoop, QTimer, QUrl
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    page = qt_web.QWebEnginePage(app)
    loop, timer, docs = QEventLoop(), QTimer(), []
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)

    def ready(content: str) -> None:
        docs.append(content)
        loop.quit()

    page.loadFinished.connect(lambda ok: page.toHtml(ready) if ok else loop.quit())
    timer.start(30000)
    page.load(QUrl.fromLocalFile(str(file)))
    loop.exec()
    timer.stop()
    page.deleteLater()
    app.sendPostedEvents(page, QEvent.Type.DeferredDelete)
    assert docs, "layout fixture did not load"
    return docs[0]


def test_real_catalog_reflows_without_hiding_wide_listing_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = Path(__file__).resolve().parents[2]
    catalog = json.loads((root / "catalog.json").read_bytes())
    pages = build_site(catalog)
    cases = {"home": pages["index.html"], "list": pages["catalog.html"]}
    expected_domains: list[str] = []
    for kind in ("plugins", "templates", "components"):
        if catalog.get(kind):
            entry = (
                max(catalog[kind], key=lambda item: len(item.get("domains") or []))
                if kind == "plugins" else catalog[kind][0]
            )
            cases[kind] = pages[entry["id"] + ".html"]
            if kind == "plugins":
                expected_domains = entry.get("domains") or []
    # Wide blocks must remain readable by scrolling *that block*, not by clipping the page.
    token = "word" * 65
    cases["wide"] = build_site(
        {"templates": [{"id": "wide", "description_file": "fixture.md"}]},
        listing_reader=lambda _: (
            f"Inline `{token}`\n\n```\n{token}\n```\n\n| {token} |\n| --- |\n| value |"
        ),
    )["wide.html"]

    frames = "".join(
        f'<iframe title="{key}" height="700" srcdoc="{html.escape(page, quote=True)}"></iframe>'
        for key, page in cases.items()
    )
    script = Path(__file__).with_name("discovery_reflow.js").read_text(encoding="utf-8")
    probe = tmp_path / "layout.html"
    probe.write_text(
        '<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy"'
        " content=\"default-src 'none'; frame-src 'self' about:; script-src 'unsafe-inline';"
        ' style-src \'unsafe-inline\'"><output id="measurements"></output>'
        + frames
        + f"<script>{script}</script>",
        encoding="utf-8",
    )
    match = re.search(
        r'<output id="measurements">([^<]+)</output>', _probe_dom(probe, monkeypatch)
    )
    assert match, "layout probe did not return measurements"
    samples = json.loads(html.unescape(match[1]))
    assert {(s["page"], s["width"]) for s in samples} == {
        (page, width) for page in cases for width in (320, 375, 1024)
    }
    for s in samples:
        assert 0 < s["client"] <= s["width"] and s["scroll"] == s["client"], s
        assert s["visibleHeading"] and not s["offscreenFacts"], s
        if s["page"] == "plugins":
            assert s["visibleDomains"] == expected_domains, s
        if s["page"] == "list" and s["sameRow"] is not None:
            assert s["sameRow"] == (s["width"] == 1024), s
        if s["page"] == "wide" and s["width"] == 320:
            assert s["scrollableBlocks"] == [True, True], s
