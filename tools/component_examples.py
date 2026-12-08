"""Offline business examples for selected component libraries, not a plugin worker.

Run a named example in an isolated *test* interpreter containing that recipe's
verified dependencies. No component code path is injected or fetched here.
A missing dependency is an error, not a passing/skipped business check. The
JSON Feed route has a separate host integration test (see candidates/components).
"""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timezone
from io import BytesIO

# (case, expected, observed); values are intentionally small, synthetic and JSON-safe.
Result = tuple[str, object, object]


def parse_feed() -> list[Result]:
    import feedparser

    # Passing stream bytes (not a URL or path) keeps this sample offline.
    rss = b"""<rss version="2.0"><channel><title>Fixture</title>
    <item><guid isPermaLink="false">A</guid><title>Example</title>
    <pubDate>Mon, 07 Dec 2026 09:00:00 +0100</pubDate></item></channel></rss>"""
    atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><title>Fixture</title>
    <entry><id>A</id><title>Example</title>
    <updated>2026-12-07T08:00:00Z</updated></entry></feed>"""
    results = []
    for label, payload, key, raw in [
        ("RSS", rss, "published", "Mon, 07 Dec 2026 09:00:00 +0100"),
        ("Atom", atom, "updated", "2026-12-07T08:00:00Z"),
    ]:
        entries = feedparser.parse(BytesIO(payload)).entries
        results.append((label + ": identities", [["A", "Example"]], [[v.id, v.title] for v in entries]))
        if entries:
            entry = entries[0]
            results.append((label + ": original date", raw, entry.get(key)))
            parsed = entry.get(key + "_parsed")
            utc = datetime(*parsed[:6], tzinfo=timezone.utc).isoformat() if parsed else None
            results.append((label + ": UTC instant", "2026-12-07T08:00:00+00:00", utc))
    missing = feedparser.parse(BytesIO(b"<rss><channel><item><title>Undated</title></item></channel></rss>"))
    results.append(("no timestamp is invented", [None], [v.get("published_parsed") for v in missing.entries]))
    return results


def structured_diff() -> list[Result]:
    from deepdiff import DeepDiff

    before = {"price": 3, "debug": {"retries": 0}}
    after = {"price": 4, "debug": {"retries": 2}}
    actual = DeepDiff(before, after, exclude_paths=["root['debug']"]).to_dict()
    return [("price changed; debug subtree ignored", {
        "values_changed": {"root['price']": {"old_value": 3, "new_value": 4}},
    }, actual)]


def minhash() -> list[Result]:
    from datasketch import MinHash

    hashes = []
    for tokens in [[b"a", b"b"], [b"b", b"a"], [b"c"]]:
        sketch = MinHash(num_perm=32, seed=7)
        for token in tokens:
            sketch.update(token)
        hashes.append(sketch)
    return [
        ("identical sets, independent insertion order", 1.0, hashes[0].jaccard(hashes[1])),
        ("disjoint fixture", 0.0, hashes[0].jaccard(hashes[2])),
    ]


def table_dom() -> list[Result]:
    from bs4 import BeautifulSoup

    doc = BeautifulSoup('<table><tr><td rowspan="2">A</td><td>1</td></tr>'
                        '<tr><td>2</td></tr></table>', "html.parser")
    rows = [[cell.get_text() for cell in row.find_all("td", recursive=False)] for row in doc.select("tr")]
    return [("raw DOM, not a rectangularized table", [["A", "1"], ["2"]], rows),
            ("span retained on source cell", "2", doc.select_one("td").get("rowspan"))]


def calendar_durations() -> list[Result]:
    from isodate import parse_duration

    month = parse_duration("P1M")
    return [
        ("fixed seconds", 93600, parse_duration("P1DT2H").total_seconds()),
        ("calendar month preserved without anchor", 1, int(month.months)),
        ("January anchor", 31, month.totimedelta(start=date(2024, 1, 1)).days),
        ("February anchor", 29, month.totimedelta(start=date(2024, 2, 1)).days),
        ("leap-year anchor", 366, parse_duration("P1Y").totimedelta(start=date(2024, 1, 1)).days),
    ]


def human_readable() -> list[Result]:
    import humanize

    try:
        humanize.i18n.activate("zh_CN")
        today = humanize.naturalday(date.today())
    finally:
        humanize.i18n.deactivate()
    return [("binary bytes", "2.0 KiB", humanize.naturalsize(2048, binary=True)),
            ("bundled simplified Chinese locale", "今天", today)]


def xlsx_roundtrip() -> list[Result]:
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from xml.etree import ElementTree as ET
    from zipfile import ZipFile

    from xlsxwriter import Workbook

    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "rows.xlsx"
        with Workbook(path, {"constant_memory": True}) as book:
            sheet = book.add_worksheet()
            sheet.write_number(0, 0, 12)
            sheet.write_number(1, 0, 34)
            sheet.write_number(2, 0, 46)  # append a new summary row
        with ZipFile(path) as archive:
            cells = ET.fromstring(archive.read("xl/worksheets/sheet1.xml")).findall(".//{*}v")
            return [("data and appended summary", ["12", "34", "46"], [cell.text for cell in cells])]


def pdf_metadata() -> list[Result]:
    from pypdf import PdfReader, PdfWriter

    buf = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.add_metadata({"/Title": "Local example"})
    writer.write(buf)
    buf.seek(0)
    reader = PdfReader(buf)
    return [("one page", 1, len(reader.pages)),
            ("roundtrip title", "Local example", reader.metadata.title),
            ("no reconstructed text on blank page", "", reader.pages[0].extract_text())]


def natural_dates() -> list[Result]:
    from dateparser import parse

    settings = {"RELATIVE_BASE": datetime(2026, 12, 7, 10)}
    yesterday = parse("昨天", languages=["zh"], settings=settings)
    inferred = parse("November 30", languages=["en"], settings=settings)
    strict = parse("November 30", languages=["en"], settings={**settings, "STRICT_PARSING": True})
    return [("relative base", "2026-12-06", yesterday.date().isoformat() if yesterday else None),
            ("missing year default may infer date", 2026, inferred.year if inferred else None),
            ("strict incomplete date", None, strict.isoformat() if strict else None)]


def article_text() -> list[Result]:
    from trafilatura import extract

    paragraphs = "".join(
        f"<p>Section {n}: a local audit of the Silver Cabin ledger. The report "
        "compares catalogued dates, verifies units and explains how to interpret its results.</p>"
        for n in range(3)
    )
    page = ("<html><body><nav>NavigationMarker</nav><article><h1>Silver Cabin</h1>"
            f"{paragraphs}</article><footer>FooterMarker</footer></body></html>")
    text = extract(page, include_links=False) or ""
    return [("article text present", True, "Silver Cabin ledger" in text),
            ("fixture navigation absent", False, "NavigationMarker" in text),
            ("fixture footer absent", False, "FooterMarker" in text)]


def html_markdown() -> list[Result]:
    from markdownify import markdownify

    output = markdownify('<h1>Local</h1><p><strong>A</strong> <a href="more">Detail</a></p>',
                         heading_style="ATX")
    return [(marker, True, marker in output) for marker in ("# Local", "**A**", "[Detail](more)")]


def text_encoding() -> list[Result]:
    from ftfy import fix_text

    return [(text, expected, fix_text(text)) for text, expected in [
        ("cafÃ©", "café"), ("中文", "中文"), ("A�B", "A�B"),
    ]]


EXAMPLES = {"parse-feed": parse_feed, "deepdiff": structured_diff, "dedup-simhash": minhash,
            "extract-table": table_dom, "isodate": calendar_durations, "humanize": human_readable,
            "fix-text-encoding": text_encoding, "parse-datetime": natural_dates,
            "pypdf": pdf_metadata, "export-xlsx-stream": xlsx_roundtrip,
            "extract-article": article_text, "convert-markdown": html_markdown, "markdownify": html_markdown}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("component", choices=sorted(EXAMPLES))
    cid = parser.parse_args().component
    try:
        results = [{"case": case, "expected": expected, "actual": actual, "matches": actual == expected}
                   for case, expected, actual in EXAMPLES[cid]()]
    except Exception as exc:
        print(json.dumps({"component": cid, "ok": False, "error": f"{type(exc).__name__}: {exc}"}))
        return 1
    ok = bool(results) and all(result["matches"] for result in results)
    print(json.dumps({"component": cid, "ok": ok, "checks": results}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
