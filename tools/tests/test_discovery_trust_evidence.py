# SPDX-License-Identifier: MIT
"""The public detail page reports references in the catalog, not guesses about files or verification."""

from __future__ import annotations

import json
import re
from html import unescape
from pathlib import Path

import pytest
from discovery import build_site

_REGISTRY = Path(__file__).resolve().parents[2]
_REPO = "fixture/market"
_BLOB = f"https://github.com/{_REPO}/blob/main/"
_REFERENCE_ROWS = {
    "包清单": "package_manifest_file",
    "创作者包签名": "creator_package_signature_file",
    "维护者包签名": "maintainer_package_signature_file",
    "创作者单文件签名（兼容）": "creator_signature_file",
    "创作者身份": "creator_identity_file",
}


def _facts(detail: str) -> dict[str, str]:
    panel = detail.split("<summary>信任信息（默认折叠）</summary>", 1)[1].split("</details>", 1)[0]
    return dict(re.findall(r"<dt>([^<]+)</dt><dd>(.*?)</dd>", panel, re.DOTALL))


def _check_evidence(detail: str, entry: dict) -> None:
    rows = _facts(detail)
    ref = entry.get("maintainer_package_signature_file")
    if isinstance(ref, str) and ref.strip():
        assert "目录已列出复签文件" in rows["维护者复签"]
        assert '<span class="b b-reviewed">已审核</span>' in detail
    else:
        assert "目录未列出复签文件" in rows["维护者复签"]
        assert "不能据此判断是否已复签" in rows["维护者复签"]
        assert 'class="b b-reviewed"' not in detail
    for label, field in _REFERENCE_ROWS.items():
        raw = entry.get(field)
        if isinstance(raw, str) and raw.strip():
            links = re.findall(r'href="([^"]*)"', rows.get(label, ""))
            assert [unescape(url) for url in links] == [_BLOB + raw.strip()], (entry["id"], label)
        else:
            assert label not in rows, (entry["id"], label)


def test_real_catalog_detail_pages_report_only_indexed_package_evidence() -> None:
    catalog = json.loads((_REGISTRY / "catalog.json").read_bytes())
    pages = build_site(catalog, repo=_REPO, assets_root=_REGISTRY)
    for group in ("components", "templates", "plugins"):
        assert catalog[group]
        for entry in catalog[group]:
            _check_evidence(pages[entry["id"] + ".html"], entry)


@pytest.mark.parametrize("review_ref", [None, "  ", False, True, "evidence/independent-review.sig"])
def test_component_creator_references_do_not_imply_maintainer_review(review_ref) -> None:
    entry = {
        "id": "example", "publisher": "official", "recipe_file": "meta/recipe.json",
        "recipe_signature_file": "legacy/recipe.json.sig",  # keep this independently indexed URL
        "package_manifest_file": "evidence/files.json",
        "creator_package_signature_file": "evidence/author-package.sig",
        "creator_signature_file": "legacy/author-file.sig",
    }
    if review_ref is not None:
        entry["maintainer_package_signature_file"] = review_ref
    detail = build_site({"official_publishers": ["official"], "components": [entry]}, repo=_REPO)["example.html"]
    _check_evidence(detail, entry)
    assert '<span class="b b-official">官方</span>' in detail
    assert f'href="{_BLOB}legacy/recipe.json.sig"' in _facts(detail)["配方签名"]
    assert "meta/package.manifest.maintainer.sig" not in detail


def test_legacy_single_file_signature_does_not_imply_a_signed_package_manifest() -> None:
    entry = {"id": "legacy/entry", "creator_signature_file": "old/creator.sig",
             "signature_file": "old/template.yaml.sig"}
    detail = build_site({"templates": [entry]}, repo=_REPO)["legacy/entry.html"]
    _check_evidence(detail, entry)
    assert f'href="{_BLOB}old/template.yaml.sig"' in _facts(detail)["条目签名"]
