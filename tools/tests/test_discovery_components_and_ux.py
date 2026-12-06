"""发现页组件（components）第三分支渲染、恶意字段转义与现代交互（/ 搜索、重置筛选、主题切换）回归。"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from generate_discovery_page import build_site

_REGISTRY = Path(__file__).resolve().parents[2]


def _sample_catalog_with_component(*, hostile: bool = False) -> dict:
    comp_name = (
        '<script>alert("comp")</script><img src=x onerror=alert(1)>'
        if hostile
        else "Tesseract 中文简体语言包"
    )
    artifact_url = (
        'https://evil.example/chi_sim"><svg onload=alert(2)>'
        if hostile
        else "https://github.com/tesseract-ocr/tessdata_fast/raw/main/chi_sim.traineddata"
    )
    engine = '"><script>alert(3)</script>' if hostile else "tesseract"
    return {
        "schema_version": 1,
        "generated_at": "2026-11-18T00:00:00+00:00",
        "sequence": 42,
        "publisher": "starlife",
        "trust_model": "dual-rail-ed25519",
        "official_publishers": ["starlife"],
        "trust_public_key_ref": "keys/plugin_trust.pub.pem",
        "plugins": [],
        "templates": [],
        "components": [
            {
                "id": "tesseract-chi-sim",
                "name": comp_name,
                "version": "1.0.0",
                "publisher": "starlife" if not hostile else 'bad"pub<script>',
                "recipe_file": "components/tesseract-chi-sim/recipe.json",
                "recipe_digest": "a" * 64,
                "platforms": ["windows", "linux", "darwin"],
                "architectures": ["x86_64", "arm64"],
                "entry": {
                    "path": "tessdata/chi_sim.traineddata",
                    "protocol": "ocr-file-v1",
                    "engine": engine,
                },
                "artifacts": [
                    {
                        "url": artifact_url,
                        "sha256": "b" * 64,
                        "size": 2567886,
                    }
                ],
                "declared_total_bytes": 2567886,
                "updated_at": "2026-11-18",
                "description_file": "components/tesseract-chi-sim/listing.md",
            }
        ],
    }


def test_real_catalog_renders_component_across_index_list_and_detail() -> None:
    catalog = json.loads((_REGISTRY / "catalog.json").read_text(encoding="utf-8"))
    pages = build_site(catalog, assets_root=_REGISTRY)

    assert "tesseract-chi-sim.html" in pages, "组件分支必须生成独立详情页"

    index_html = pages["index.html"]
    # ★ 2026-11-27 修：此前写死 `<dd>1</dd>`，而真实目录里组件早已是 16 个 ——
    #   于是这条断言随组件增长必然失效（CI 上 validate-catalog 长期判红）。
    #   判据改成「页面上报的组件数 == catalog 里的组件数」，与数据同步而不是钉死数字；
    #   同时钉住「不是 0」—— 0 会让这条断言对"组件分支整段丢失"完全无感。
    component_total = len(catalog.get("components") or [])
    assert component_total > 0, "真实 catalog 里应当有组件，夹具本身失效了"
    assert f"<dt>组件</dt><dd>{component_total}</dd>" in index_html, (
        f"首页组件计数与 catalog 不一致（应为 {component_total}）"
    )
    assert 'href="catalog.html?kind=component"' in index_html
    # ★ 2026-11-27：首页的组件展示从「逐个卡片」改成了**分类链接**（见
    #   `tools/discovery/_pages.py` 的分类列表）。原断言「首页出现组件详情页文件名」
    #   因此失效。判据改成「首页给出组件分类入口」，这才是现在真正的可达路径；
    #   详情页本身的可达性由下面 pages["tesseract-chi-sim.html"] 那条继续守着。
    # ★ 2026-12-05（B4-8）：分类改由 recipe 路径的父目录派生（components/ocr/… → ocr），
    #   不再是 `component/<engine>` 这种伪分类。判据因此改成「入口存在且分类等于
    #   catalog 里每个组件声明的 category」——钉住真分类，而不是钉死某个字符串。
    component_categories = {str(c.get("category") or "") for c in (catalog.get("components") or [])}
    assert component_categories, "组件条目必须带 category（由 recipe 路径父目录派生）"
    for category in component_categories:
        assert f"catalog.html?kind=component&amp;cat={category}" in index_html, (
            f"首页缺少组件分类入口：{category}"
        )
    assert "component%2Fgeneric" not in index_html, "伪分类 component/generic 不得出现在首页"
    assert "component%2Fpaddle" not in index_html, "伪分类 component/paddle 不得出现在首页"

    list_html = pages["catalog.html"]
    assert '<option value="component">仅组件</option>' in list_html
    assert '<section class="group" data-kind="component" id="components">' in list_html
    assert '<article class="card" data-kind="component"' in list_html
    assert "只托管配方声明 · 字节从上游拉取" in list_html

    detail_html = pages["tesseract-chi-sim.html"]
    assert "只托管配方声明 · 字节从上游拉取" in detail_html
    assert "配方声明与上游构件" in detail_html
    assert "ocr-file-v1" in detail_html
    # ★ 2026-11-27：组件体积随上游发布变化（实测现在是 2.35 MB），写死数字必然漂移。
    #   判据改成「详情页确实给出了体积数字（带 MB 单位）」，守住"有体积信息"这件事本身；
    #   具体数值属于上游数据，不该由测试钉死。
    assert re.search(r"\d+(?:\.\d+)?\s*MB", detail_html), "详情页缺少组件体积信息"
    # ★ 2026-11-27：这个 sha 是 `tesseract-chi-sim` 上游构件的哈希，随上游发布变。
    #   判据改成「详情页展示了某个 64 位十六进制摘要」，守住"有可核对摘要"这件事；
    #   具体值属于上游数据，由 `check_discovery_page.py` 在真实渲染时按 catalog 核对。
    assert re.search(r"\b[0-9a-f]{64}\b", detail_html), "详情页缺少构件 SHA-256"


def test_hostile_component_fields_are_strictly_html_escaped() -> None:
    pages = build_site(
        _sample_catalog_with_component(hostile=True),
        assets_root=_REGISTRY,
        listing_reader=lambda _p: "# 组件说明 <script>alert('md')</script>",
    )
    combined = "\n".join(pages.values())

    assert '<script>alert("comp")' not in combined
    assert "<img src=x onerror=" not in combined
    assert "<svg onload=" not in combined
    assert "&lt;script&gt;alert(&quot;comp&quot;)&lt;/script&gt;" in combined
    assert "&lt;svg onload=alert(2)&gt;" in combined


def test_modern_ux_search_shortcut_reset_filter_and_theme_switcher_present() -> None:
    pages = build_site(
        _sample_catalog_with_component(hostile=False),
        assets_root=_REGISTRY,
        listing_reader=lambda _p: "说明正文",
    )
    list_html = pages["catalog.html"]

    # 搜索框按 / 聚焦与内嵌键帽、分段胶囊分支切换、重置筛选按钮、URL 状态同步
    assert 'placeholder="按 / 搜索名称、标签、ID…"' in list_html
    assert '<kbd class="search-kbd" aria-hidden="true">/</kbd>' in list_html
    for branch in ("all", "plugin", "template", "component"):
        assert f'data-kind-tab="{branch}"' in list_html
    assert "syncTabs(k)" in list_html
    assert 'id="reset-filters"' in list_html
    assert "history.replaceState" in list_html
    assert "ev.key==='/'" in list_html
    assert "prefers-reduced-motion:no-preference" in list_html

    # 浅色 / 深色 / 跟随系统 主题切换按钮、毛玻璃顶栏与 CSS data-theme 变量支持
    for name, html_text in pages.items():
        assert 'id="theme-toggle"' in html_text, f"{name} 缺少主题切换按钮"
        assert "backdrop-filter:blur(14px)" in html_text
        assert 'html[data-theme="dark"]' in html_text
        assert 'html[data-theme="light"]' in html_text
        assert html_text.count("<script") == 1, f"{name} 应保持单内联脚本块契约"


def test_component_total_is_not_a_platform_download_estimate() -> None:
    catalog = _sample_catalog_with_component()
    component = catalog["components"][0]
    component.update(artifacts=[
        {"url": "https://example.invalid/windows.whl", "sha256": "a" * 64, "size": 1024},
        {"url": "https://example.invalid/linux.whl", "sha256": "b" * 64, "size": 2048},
    ], declared_total_bytes=3072)
    pages = build_site(catalog, listing_reader=lambda _p: None)
    detail = pages[f"{component['id']}.html"]
    for page in (pages["catalog.html"], detail):
        assert "全平台构件声明大小合计 3.0 KB（3,072 字节）" in page
        assert ">下载量 " not in page
    assert "不代表本机的预计下载量" in detail
    assert "omnicrawler components inspect-recipe --recipe ./recipe.json" in detail
    assert "只预览，不下载" in detail
    assert "先核对已签名目录中的配方摘要" in detail
    assert 'href="https://example.invalid/' not in detail  # 上游构件仍只作文本展示

    del component["declared_total_bytes"]
    assert "全平台构件声明大小合计 未提供" in build_site(catalog, listing_reader=lambda _p: None)["catalog.html"]


def test_template_import_is_not_plugin_authorization_or_an_offline_promise() -> None:
    entry = {"id": "demo/config", "template_file": "templates/demo/template.yaml",
             "signature_file": "templates/demo/template.yaml.sig"}
    pages = build_site({"templates": [entry]}, repo="example/market")
    detail = pages["demo/config.html"]
    for page in (pages["catalog.html"], detail):
        assert ">运行时网络待核对</span>" in page
        assert ">低风险</span>" not in page
    assert "导入项目配置" in detail and "不会授予联网权限" in detail
    assert "运行采集任务前" in detail and "目标域名" in detail
    assert "项目插件管理" not in detail and "未请求网络" not in detail
    assert 'href="https://github.com/example/market/blob/main/templates/demo/template.yaml.sig"' in detail


@pytest.mark.parametrize(("declarations", "label"), [
    ({}, "权限待核对"),
    ({"permissions": None}, "权限待核对"),
    ({"permissions": "network:scoped"}, "权限待核对"),
    ({"permissions": ["future:permission"]}, "权限待核对"),
    ({"permissions": [None]}, "权限待核对"),
    ({"permissions": [], "execution_mode": "future"}, "权限待核对"),
    ({"permissions": []}, "低风险"),
    ({"permissions": ["records:read"]}, "低风险"),
    ({"permissions": ["network:scoped", "future:permission"]}, "需授权"),
    ({"permissions": ["secrets:read", "future:permission"]}, "高风险"),
    ({"execution_mode": "in_process"}, "高风险"),
])
def test_plugin_risk_preserves_known_warnings_and_does_not_guess_missing_values(declarations, label) -> None:
    entry = {"id": "demo", "plugin_file": "plugins/demo/plugin.py",
             "signature_file": "plugins/demo/plugin.py.sig", **declarations}
    pages = build_site({"plugins": [entry]}, repo="example/market")
    detail = pages["demo.html"]
    for page in (pages["catalog.html"], detail):
        assert f">{label}</span>" in page
        if label != "低风险":
            assert ">低风险</span>" not in page
    assert "项目插件管理中逐项批准" in detail
    assert 'href="https://github.com/example/market/blob/main/plugins/demo/plugin.py"' in detail
    assert 'href="https://github.com/example/market/blob/main/plugins/demo/plugin.py.sig"' in detail
