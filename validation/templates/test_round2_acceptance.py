"""Offline acceptance of the December phase-two template candidates (no public origins)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

import pytest
import yaml
from omnicrawler._version import __version__
from omnicrawler.core.config import AppConfig
from omnicrawler.core.market_semver import core_version_satisfies
from omnicrawler.core.models import CrawlRequest, FetchResult
from omnicrawler.extraction.extractors import HTMLProcessor, JSONProcessor
from omnicrawler.services.template_verification import verify_fixture
from omnicrawler.sources.sources import GenericSource
from omnicrawler.templates.template_catalog import TemplateCatalog
from omnicrawler.templates.verification import VerificationStore, digest
from test_template_candidates import endpoint, run_project  # noqa: F401

MARKET = Path(__file__).resolve().parents[2]
VERSIONS = {
    "1.1.2": "discourse-topics openmeteo-weather gitlab-projects",
    "1.1.3": "openalex-works",
    "1.0.2": "mediawiki-category sec-edgar arxiv-oai wikipedia-category twitter-profile twitter-search weibo-search xiaohongshu-note zhihu-topic usgs-earthquakes",
    "2.0.1": "shopify-public",
    "1.0.1": "local-geojson gtfs-stops",
    "1.1.1": "worldbank-indicators openaq-air datacite-dois europepmc-literature wikidata-sparql github-public-issues gtfs-static",
}
CANDIDATES = {
    slug: next((MARKET / "candidates/templates").glob(f"*/market/{slug}/{version}"))
    for version, slugs in VERSIONS.items()
    for slug in slugs.split()
}
SPECIAL = {"openmeteo-weather", "gtfs-stops", "arxiv-oai", "gtfs-static"}


def read(path):
    return json.loads(path.read_bytes())


def task(slug, *, default_page_budget=False, **overrides):
    """Render a supported version for paging tests. Never override runtime compatibility."""
    folder = CANDIDATES[slug]
    doc = yaml.safe_load((folder / "template.yaml").read_bytes())
    tid = doc["template"]["id"]
    params = {**read(folder / "sample/fixture.json").get("parameters", {}), **overrides}
    if default_page_budget:
        params.pop("max_pages", None)
    if not core_version_satisfies(doc["template"]["compatible_core"], __version__):
        # New GitLab/OpenAlex null fidelity requires 1.3.2. Their pagination was
        # already present in these previous compatible market versions. Exercise
        # THAT version on older hosts, only after proving all paging inputs equal.
        previous = {"gitlab-projects": "1.1.1", "openalex-works": "1.1.2"}[slug]
        with pytest.raises(ValueError, match="1.3.2"):
            TemplateCatalog(folder).render(tid, params)
        folder = MARKET / "templates" / tid.replace("/", "--") / "versions" / previous
        old = yaml.safe_load((folder / "template.yaml").read_bytes())
        assert old["template"]["id"] == tid and old["template"]["version"] == previous
        for section in ("source", "crawl", "http", "outputs"):
            assert doc[section] == old[section]
        assert doc["template"]["placeholders"] == old["template"]["placeholders"]
    return TemplateCatalog(folder).render(tid, params)


def page(request, obj, *, headers=None, is_html=False):
    body = (
        obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False).encode()
    )
    return FetchResult(
        request,
        request.url,
        200,
        {
            "content-type": "text/html; charset=utf-8"
            if is_html
            else "application/json",
            **(headers or {}),
        },
        body,
        0,
    )


def extract(slug, obj, *, url="https://example.test/items"):
    folder = CANDIDATES[slug]
    raw = yaml.safe_load((folder / "template.yaml").read_bytes())
    config = AppConfig(folder / "template.yaml", folder, raw, folder)
    mode = raw["extract"]["mode"]
    processor = HTMLProcessor(config) if mode == "html" else JSONProcessor(config)
    return processor.process(page(CrawlRequest(url), obj, is_html=mode == "html"))


@pytest.mark.parametrize("slug", sorted(CANDIDATES))
def test_candidate_sample_contract(slug, tmp_path):
    root = CANDIDATES[slug]
    base = root / "sample"
    raw = yaml.safe_load((root / "template.yaml").read_bytes())
    d, truth = read(base / "fixture.json"), read(base / "expected.json")
    assert raw["template"]["version"] == root.name
    if slug in SPECIAL:
        assert d["verification_kind"] == "specialized"
        if slug in {"gtfs-stops", "openmeteo-weather"}:
            (dep,) = raw["template"]["required_plugins"]
            assert dep == {
                "id": raw["extract"]["mode"],
                "version": ">=1.0.2" if slug == "gtfs-stops" else ">=1.0.1",
            }
        if slug == "gtfs-static":
            # Candidate staging is source-only. Use the original offline test material,
            # and prove it matches the bytes shipped in the published signed version.
            assert d["binary_fixture"] == "feed.zip"
            fixture = (
                MARKET
                / "validation/template_samples_round2/transport/market/gtfs-static/sample/feed.zip"
            )
            assert not (base / "feed.zip").exists()
            package = (
                MARKET / "templates/transport--market--gtfs-static/versions" / root.name
            )
            blob = fixture.read_bytes()
            assert (package / "sample/feed.zip").read_bytes() == blob
            saved, member = truth
            assert saved["bytes"] == len(blob)
            assert saved["sha256"] == hashlib.sha256(blob).hexdigest()
            with ZipFile(fixture) as feed:
                assert feed.testzip() is None
                data = feed.read(member["path"])
                assert member["bytes"] == len(data)
                assert member["sha256"] == hashlib.sha256(data).hexdigest()
        return
    assert (
        d.get("verification_kind", "builtin_processor") == "builtin_processor" and truth
    )
    result = extract(slug, (base / "body.txt").read_bytes(), url=d["url"])
    actual = [r.data for r in result.records]
    assert actual == truth and digest(actual) == digest(truth)
    catalog, tid = TemplateCatalog(root), raw["template"]["id"]
    if not core_version_satisfies(raw["template"]["compatible_core"], __version__):
        with pytest.raises(ValueError, match="1.3.2"):
            catalog.render(tid, d.get("parameters", {}))
        return  # boundary replay above is not a claim this host can install the template
    receipt = verify_fixture(
        catalog,
        tid,
        d["url"],
        base / "body.txt",
        base / "expected.json",
        values=d.get("parameters", {}),
        store=VerificationStore(tmp_path / "fixture.sqlite"),
    )
    assert receipt["ok"] and not receipt["network_accessed"], receipt


@pytest.mark.parametrize(
    "slug,field",
    [
        ("usgs-earthquakes", "magnitude"),
        ("gitlab-projects", "description"),
        ("openalex-works", "doi"),
    ],
)
def test_published_null_contract_and_golden_are_identical(slug, field):
    candidate = CANDIDATES[slug]
    doc = yaml.safe_load((candidate / "template.yaml").read_bytes())
    tid = doc["template"]["id"]
    assert doc["template"]["compatible_core"] == ">=1.3.2"
    assert doc["template"]["min_core_version"] == "1.3.2"
    assert doc["extract"]["fields"][field]["preserve_null"] is True
    entry = next(
        e for e in read(MARKET / "catalog.json")["templates"] if e["id"] == tid
    )
    assert entry["version"] == candidate.name and entry["compatible_core"] == ">=1.3.2"
    signed = (MARKET / entry["template_file"]).parent
    for member in (
        "template.yaml",
        "sample/fixture.json",
        "sample/body.txt",
        "sample/expected.json",
    ):
        assert (candidate / member).read_bytes() == (signed / member).read_bytes()
    d, truth = (
        read(signed / "sample/fixture.json"),
        read(signed / "sample/expected.json"),
    )
    result = extract(slug, (signed / "sample/body.txt").read_bytes(), url=d["url"])
    actual = [row.data for row in result.records]
    assert field in truth[1] and truth[1][field] is None
    assert actual == truth and digest(actual) == digest(truth)


@pytest.mark.parametrize(
    "slug,name",
    [
        ("twitter-search", "quoted-status-link"),
        ("twitter-profile", "quoted-status-link"),
        ("zhihu-topic", "microdata-counts"),
        ("worldbank-indicators", "explicit-null-vs-absent"),
    ],
)
def test_source_reviewed_regressions(slug, name):
    base = CANDIDATES[slug] / "sample/regressions" / name
    result = extract(
        slug, (base / "body.txt").read_bytes(), url=read(base / "fixture.json")["url"]
    )
    assert [r.data for r in result.records] == read(base / "expected.json")


@pytest.mark.parametrize("slug", ["mediawiki-category", "wikipedia-category"])
def test_confirmed_collection_error_is_not_deletion_evidence(slug):
    assert extract(slug, {"query": {"categorymembers": []}}).confirmed_empty is True
    for payload in (
        {"error": {"code": "badtitle"}},
        {"error": {"code": "maxlag"}},
        {"query": {}},
        {"query": {"categorymembers": {}}},
    ):
        with pytest.raises(ValueError, match="不能当作零条"):
            extract(slug, payload)


def test_wikidata_ask_is_not_an_empty_select():
    with pytest.raises(ValueError, match="不能当作零条"):
        extract("wikidata-sparql", {"head": {}, "boolean": False})
    assert extract(
        "wikidata-sparql", {"head": {}, "results": {"bindings": []}}
    ).confirmed_empty


@pytest.mark.parametrize("slug", ["gitlab-projects", "europepmc-literature"])
def test_six_pages_with_global_budget_preserved(slug, tmp_path):
    # The golden sample is intentionally first-page only; here exercise the declared default.
    raw = task(slug, default_page_budget=True)
    assert raw["crawl"]["max_pages"] == raw["crawl"]["max_depth"] == 10
    src = GenericSource(AppConfig(tmp_path / "t.yaml", tmp_path, raw, tmp_path))
    (current,) = src.seed()
    for index in range(1, 7):
        suffix = "?p=" + str(index + 1)
        headers = (
            {"link": f'<https://gitlab.com/api/v4/projects{suffix}>; rel="next"'}
            if slug == "gitlab-projects" and index < 6
            else {}
        )
        obj = (
            {"nextCursorMark": "token" + str(index + 1)}
            if slug == "europepmc-literature" and index < 6
            else {}
        )
        children = src.discover(page(current, obj, headers=headers))
        if index < 6:
            (current,) = children
            assert current.depth == index < raw["crawl"]["max_depth"]
        else:
            assert children == []


def test_openaq_uses_only_requested_window(tmp_path):
    def seeds(**params):
        raw = task("openaq-air", **params)
        src = GenericSource(AppConfig(tmp_path / "t.yaml", tmp_path, raw, tmp_path))
        return [int(parse_qs(urlsplit(r.url).query)["page"][0]) for r in src.seed()]

    assert seeds() == [1] and seeds(first_page=2, last_page=4) == [2, 3, 4]
    with pytest.raises(ValueError):
        seeds(first_page=0)
    with pytest.raises(ValueError):
        seeds(last_page=101)


@pytest.mark.parametrize("slug", ["datacite-dois", "openalex-works"])
def test_two_pages_reach_all_101_exported_rows(slug, endpoint, tmp_path):  # noqa: F811
    origin, routes, events = endpoint
    raw = task(slug)
    path = "/works" if slug == "openalex-works" else "/dois"
    src = raw["source"]
    # Substitute only the origin and omit offline key resolution; preserve the real paging configuration.
    src["seeds"] = [origin + path]
    src.get("params", {}).pop("api_key", None)

    def serve(query):
        first = (
            query.get("cursor") == ["*"]
            if slug == "openalex-works"
            else query.get("page") is None
        )
        indices = range(1, 101) if first else [101]
        if slug == "datacite-dois":
            records = [
                {
                    "id": f"10.0000/fixture.{i}",
                    "attributes": {
                        "titles": [{"title": f"Work {i}"}],
                        "creators": [
                            {"name": "First"},
                            {"name": f"Coauthor {i}", "affiliation": ["Fixture"]},
                        ],
                    },
                }
                for i in indices
            ]
            body = {
                "data": records,
                "links": {"next": origin + path + "?page=2" if first else None},
            }
        else:
            records = [{"id": f"W{i}", "title": f"Work {i}"} for i in indices]
            body = {
                "results": records,
                "meta": {"next_cursor": "opaque=2+" if first else None},
            }
        return 200, "application/json", json.dumps(body).encode()

    routes[path] = serve
    result, sql_rows, jsonl, csv_rows, errors = run_project(
        tmp_path / "run", raw, origin
    )
    assert result["status"] == "succeeded" and not errors, (result, errors)
    assert len(events) == 2
    key = "id" if slug == "openalex-works" else "doi"
    expected = [
        "W" + str(i) if slug == "openalex-works" else f"10.0000/fixture.{i}"
        for i in range(1, 102)
    ]
    for rows in (sql_rows, jsonl, csv_rows):
        assert [row[key] for row in rows] == expected
    if slug == "datacite-dois":
        assert jsonl[-1]["creators"] == [
            {"name": "First"},
            {"name": "Coauthor 101", "affiliation": ["Fixture"]},
        ]
    else:
        assert events[1][1]["cursor"] == ["opaque=2+"]


def test_github_issue_pr_and_selectors_have_truth_not_market_labels():
    sample = CANDIDATES["github-public-issues"] / "sample"
    records = [
        r.data
        for r in extract(
            "github-public-issues", (sample / "body.txt").read_bytes()
        ).records
    ]
    assert "pull_request_api_url" not in records[0]
    assert records[1]["pull_request_api_url"].endswith("/pulls/18")
    for slug in (
        "twitter-search",
        "twitter-profile",
        "zhihu-topic",
        "xiaohongshu-note",
        "weibo-search",
    ):
        raw = yaml.safe_load((CANDIDATES[slug] / "template.yaml").read_bytes())
        assert "current-page" in raw["template"]["capabilities"]
        assert "pagination" not in raw["template"]["capabilities"]
        assert raw["crawl"]["max_pages"] == 1
