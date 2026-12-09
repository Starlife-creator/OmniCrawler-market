# SPDX-License-Identifier: MIT
"""The static discovery site must not confuse browsing with host compatibility."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from core_compatibility import core_version_satisfies
from discovery import build_site


def _entry(id_: str, requirement: str) -> dict:
    return {"id": id_, "name": id_, "compatible_core": requirement, "version": "1.0.0"}


def test_host_requirements_are_visible_without_js_and_unknown_does_not_pass() -> None:
    pages = build_site({
        "plugins": [_entry("new", ">=1.3.2"), _entry("unknown", "latest"),
                    _entry("pre", ">=1.3.2-rc.1"), {"id": "legacy"}],
        "templates": [_entry("sample", "^1.2.1")], "components": [{"id": "recipe"}],
    })
    assert 'href="new.html"' in pages["catalog.html"]
    assert "需要 OmniCrawler &gt;=1.3.2" in pages["catalog.html"]
    for name in ("new", "sample"):
        assert "不满足时仍可浏览，但不能在该宿主版本上安装" in pages[name + ".html"]
        assert '<div id="core-check" hidden' in pages[name + ".html"]
    for name in ("unknown", "legacy", "pre"):
        assert 'id="core-check"' not in pages[name + ".html"]
        assert "请在客户端核对" in pages[name + ".html"]
    assert 'id="core-check"' not in pages["recipe.html"]


@pytest.mark.parametrize("constraint", [">=1.3.2", ">1.3.1,<=1.3.10", "^1.3.2"])
def test_real_detail_compares_installed_release_without_granting_install(
    native_discovery_catalog, tmp_path: Path, constraint: str,
) -> None:
    from PySide6.QtCore import QUrl
    from PySide6.QtTest import QSignalSpy

    view, js = native_discovery_catalog
    page = build_site({"templates": [_entry("trial", constraint)]})["trial.html"]
    # Keep the visit local and prevent the synthetic page from loading subresources.
    csp = """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'">"""
    path = tmp_path / "trial.html"
    path.write_text(page.replace("<head>", "<head>" + csp, 1), encoding="utf-8")
    loaded = QSignalSpy(view.page().loadFinished)
    view.load(QUrl.fromLocalFile(str(path)))
    assert (loaded.count() or loaded.wait(10000)) and loaded.at(0)[0]

    assert js("!document.getElementById('core-check').hidden")

    def show(value: str) -> str:
        return js("""(() => {
          const field=document.getElementById('core-version');
          field.value=%s; field.dispatchEvent(new Event('input'));
          return document.getElementById('core-check-result').textContent;
        })()""" % json.dumps(value))

    for version in ("1.3.1", "1.3.2", "v1.3.10", "1.4.0", "2.0.0", "1.3.9007199254740993"):
        message = show(version)
        if core_version_satisfies(constraint, version.removeprefix("v")):
            assert " 满足" in message and "依赖与验签仍由客户端检查" in message
        else:
            assert "不可用" in message
    for invalid in ("v", "1.03.2", "1.3", "1.3.2-rc.1", "1.3.2+build"):
        assert "无法判断" in show(invalid)
    assert show("") == ""
    assert constraint in js("document.querySelector('main').textContent")
