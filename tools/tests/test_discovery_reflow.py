# SPDX-License-Identifier: MIT
"""Measure the offline discovery pages in a real layout engine, without installing a browser."""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from generate_discovery_page import build_site


def _browser_candidates():
    # Windows browsers normally register with the OS, not on PATH. Bare --version
    # can open their regular desktop window; use the headless render itself as probe.
    if sys.platform == "win32":
        paths = [shutil.which(name) for name in ("chrome.exe", "msedge.exe", "chromium.exe")]
        for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            if root := os.environ.get(variable):
                for relative in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
                    path = Path(root) / relative
                    if path.is_file():
                        paths.append(str(path))
        return [(Path(path).stem, path, False) for path in dict.fromkeys(paths) if path]
    return [(name, exe, True) for name in ("google-chrome", "chromium", "chromium-browser")
            if (exe := shutil.which(name))]


def _probe_dom(file: Path) -> str:
    diagnostics = []
    for index, (name, exe, version_probe) in enumerate(_browser_candidates()):
        for attempt in range(2):
            try:
                if version_probe:
                    subprocess.run([exe, "--version"], capture_output=True, timeout=5, check=True)
                response = subprocess.run(
                    [exe, "--headless", "--no-first-run", "--disable-background-networking",
                     "--disable-component-update", f"--user-data-dir={file.parent / f'profile-{index}-{attempt}'}",
                     "--dump-dom", file.as_uri()],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, timeout=30,
                ).stdout
                if re.search(r'<output id="measurements">[^<]+</output>', response):
                    return response
                diagnostics.append(f"{name} attempt {attempt + 1}: no layout measurements")
            except (OSError, subprocess.SubprocessError) as exc:
                diagnostics.append(f"{name} attempt {attempt + 1}: {str(exc)[:250]}")

    # QtWebEngine startup may terminate its native process rather than raise a Python
    # exception. Keep such failures local to this check, not the entire pytest session.
    try:
        qt = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).with_name("discovery_reflow_qt.py")), str(file)],
            cwd=file.parent, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=38,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        diagnostics.append(f"Qt WebEngine: {str(exc)[:250]}")
    else:
        if qt.returncode == 0 and re.search(r'<output id="measurements">[^<]+</output>', qt.stdout):
            return qt.stdout
        if qt.returncode == 77 and not diagnostics and not os.getenv("CI"):
            pytest.skip("No Chrome, Edge or Qt WebEngine is installed")
        diagnostics.append(f"Qt WebEngine exited {qt.returncode}: {qt.stderr[-250:]}")
    pytest.fail("No real browser returned layout measurements: " + "; ".join(diagnostics))


def test_real_catalog_reflows_without_hiding_wide_listing_content(tmp_path: Path) -> None:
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
        r'<output id="measurements">([^<]+)</output>', _probe_dom(probe)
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


def test_browser_probe_retries_a_version_timeout_without_skipping_render(tmp_path, monkeypatch):
    file = tmp_path / "probe.html"
    file.write_text("<!doctype html>")
    monkeypatch.setattr(sys.modules[__name__], "_browser_candidates", lambda: [("chrome", "chrome", True)])
    calls = []
    def fake(argv, **kwargs):
        calls.append((tuple(argv), kwargs["timeout"]))
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
        return subprocess.CompletedProcess(argv, 0, stdout='<output id="measurements">measured</output>')
    monkeypatch.setattr(subprocess, "run", fake)
    assert _probe_dom(file) == '<output id="measurements">measured</output>'
    assert [limit for _, limit in calls] == [5, 5, 30]
    assert "--dump-dom" in calls[-1][0]


def test_windows_discovery_finds_installed_edge_without_opening_a_regular_window(tmp_path, monkeypatch):
    edge = tmp_path / "Microsoft/Edge/Application/msedge.exe"
    edge.parent.mkdir(parents=True)
    edge.touch()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(shutil, "which", lambda _: None)
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        monkeypatch.setenv(variable, str(tmp_path))
    assert _browser_candidates() == [("msedge", str(edge), False)]


def test_qt_native_crash_fails_one_check_not_the_runner(tmp_path, monkeypatch):
    file = tmp_path / "probe.html"
    file.touch()
    monkeypatch.setattr(sys.modules[__name__], "_browser_candidates", lambda: [])
    def crashed(argv, **kwargs):
        assert argv[0] == sys.executable and "discovery_reflow_qt.py" in argv[-2]
        assert kwargs["timeout"] > 0 and kwargs["env"]["QT_QPA_PLATFORM"] == "offscreen"
        return subprocess.CompletedProcess(argv, 17, stdout="", stderr="native initialization failed")
    monkeypatch.setattr(subprocess, "run", crashed)
    with pytest.raises(pytest.fail.Exception, match="Qt WebEngine exited 17"):
        _probe_dom(file)
