# SPDX-License-Identifier: MIT
"""Template samples, catalogued dependency versions and local installation are independent facts."""
import hashlib
import json
from pathlib import Path

import pytest
import yaml
from discovery.build import build_site, verify_registry_catalog

ROOT = Path(__file__).resolve().parents[2]
GTFS = "transport/market/gtfs-stops"


@pytest.fixture(scope="module")
def catalog():
    verify_registry_catalog(ROOT)
    return json.loads((ROOT / "catalog.json").read_bytes())


def section(page):
    return page.split("<h2>样本与运行依赖</h2>", 1)[1].split("</section>", 1)[0]


@pytest.mark.parametrize(("plugins", "status", "linked"), [
    ([], "当前目录未收录", False),
    ([{"id": "csv-to-records"}], "当前目录未提供版本，无法比对", True),
    ([{"id": "csv-to-records", "version": "1.0.1", "versions": {"1.0.9": {}}}],
     "当前目录 v1.0.1，不满足声明", True),
    ([{"id": "csv-to-records", "version": "1.0.10"}], "当前目录 v1.0.10，满足声明", True),
    ([{"id": "csv-to-records", "version": "1.0.3-rc.1"}], "无法比对该版本要求", True),
])
def test_dependency_uses_selected_snapshot_not_history_or_sample(catalog, plugins, status, linked):
    gtfs = next(t for t in catalog["templates"] if t["id"] == GTFS)
    pages = build_site({"templates": [gtfs], "plugins": plugins}, registry_root=ROOT)
    text = section(pages[GTFS + ".html"])
    assert status in text and ("href=\"../../csv-to-records.html\"" in text) == linked
    assert "已含专用流程样本" in text and "不代表本机已安装或启用" in text


def make_package(root, declared, descriptor, mode="html"):
    meta = {} if declared is None else {"required_plugins": declared}
    content = yaml.safe_dump({"template": meta, "extract": {"mode": mode}}).encode()
    files = {"template.yaml": content, "sample/fixture.json": descriptor,
             "sample/body.txt": b"<h1>A</h1>", "sample/expected.json": b"[]"}
    (root / "sample").mkdir()
    for name, data in files.items():
        (root / name).write_bytes(data)
    manifest = {"package_type": "template", "package_id": "trial", "version": "1.0.0",
                "files": {name: "sha256:" + hashlib.sha256(data).hexdigest() for name, data in files.items()}}
    raw = json.dumps(manifest).encode()
    (root / "package.manifest.json").write_bytes(raw)
    return {"id": "trial", "version": "1.0.0", "package_manifest_file": "package.manifest.json",
            "package_manifest_sha256": hashlib.sha256(raw).hexdigest()}


def test_bad_fixture_cannot_hide_verified_dependency_or_turn_unverified_into_none(tmp_path):
    entry = make_package(tmp_path, [{"id": "reader", "version": ">=2.0.0"}], b"{")
    def render():
        pages = build_site({"templates": [entry], "plugins": [{"id": "reader", "version": "1.9.9"}]},
                           registry_root=tmp_path)
        return section(pages["trial.html"])
    text = render()
    assert "样本描述无法解析" in text and "v1.9.9，不满足声明" in text
    (tmp_path / "template.yaml").write_text("changed", encoding="utf-8")
    text = render()
    assert "无法核验模板的插件依赖" in text and "未声明外部插件" not in text and 'reader.html' not in text


@pytest.mark.parametrize(("declared", "expected"), [
    ([], "签名模板未声明外部插件"),
    ("bad shape", "无法核验模板的插件依赖"),
    ([{"id": "reader", "version": "*"}], "无法比对该版本要求"),
    ([{"id": "reader"}], "模板未声明版本范围"),
    ([{"id": "reader", "version": ">=1.0.0,<2.0.0"}], "v1.0.3，满足声明"),
])
def test_sample_facts_survive_unknown_or_absent_dependency(tmp_path, declared, expected):
    entry = make_package(tmp_path, declared, b'{"url":"https://example.invalid/offline"}')
    pages = build_site({"templates": [entry], "plugins": [{"id": "reader", "version": "1.0.3"}]},
                       registry_root=tmp_path)
    text = section(pages["trial.html"])
    assert expected in text and "已含内置处理器固定样本" in text


def test_unlisted_legacy_processor_is_not_evidence_of_no_dependency(tmp_path):
    entry = make_package(tmp_path, None, b'{"url":"offline","verification_kind":"specialized"}', mode="old-reader")
    pages = build_site({"templates": [entry]}, registry_root=tmp_path)
    text = section(pages["trial.html"])
    assert "已含专用流程样本" in text and "无法核验模板的插件依赖" in text
    assert "未声明外部插件" not in text and "old-reader.html" not in text


def test_two_current_plugin_templates_in_real_local_browser(native_discovery_catalog, catalog, tmp_path):
    """Render the actual signed snapshot, then read both visible statuses with JavaScript disabled."""
    from PySide6.QtCore import QEventLoop, QTimer, QUrl
    from PySide6.QtTest import QSignalSpy
    from PySide6.QtWebEngineCore import QWebEngineSettings

    pages = build_site(catalog, registry_root=ROOT)
    selected = {p["id"]: p["version"] for p in catalog["plugins"]}
    view, _ = native_discovery_catalog
    page = view.page()
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, False)
    csp = '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
    def read_page_text():
        output = []
        loop = QEventLoop()
        page.toPlainText(lambda value: (output.append(value), loop.quit()))
        if not output:
            QTimer.singleShot(5000, loop, loop.quit)
            loop.exec()
        return output

    for tid, pid in [(GTFS, "csv-to-records"), ("environment/market/openmeteo-weather", "hourly-weather-rows")]:
        path = tmp_path / (tid + ".html")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(pages[tid + ".html"].replace("<head>", "<head>" + csp, 1), encoding="utf-8")
        loaded = QSignalSpy(page.loadFinished)
        view.load(QUrl.fromLocalFile(str(path)))
        assert (loaded.count() or loaded.wait(10000)) and loaded.at(0)[0]
        output = read_page_text()
        assert output and "已含专用流程样本" in output[0]
        assert pid in output[0] and f"当前目录 v{selected[pid]}，满足声明" in output[0]
        assert "不代表本机已安装或启用" in output[0]
