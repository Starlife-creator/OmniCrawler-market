# SPDX-License-Identifier: MIT
"""A visitor reviewing an entry must not need a mouse tooltip to read its declarations."""

from __future__ import annotations

import json
from html.parser import HTMLParser
from pathlib import Path

from discovery import build_site


class _Chips(HTMLParser):
    """Take chip text, not title attributes or text appearing elsewhere in the listing."""

    def __init__(self, page: str, kind: str) -> None:
        super().__init__()
        self.kind = "chip-" + kind
        self.inside = False
        self.items: list[str] = []
        self.feed(page)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "span" and self.kind in (dict(attrs).get("class") or "").split():
            self.inside = True
            self.items.append("")

    def handle_data(self, data: str) -> None:
        if self.inside:
            self.items[-1] += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "span":
            self.inside = False


def test_every_real_plugin_domain_can_be_read_as_text_on_its_detail_page() -> None:
    root = Path(__file__).resolve().parents[2]
    catalog = json.loads((root / "catalog.json").read_bytes())
    pages = build_site(catalog)
    for plugin in catalog["plugins"]:
        assert _Chips(pages[plugin["id"] + ".html"], "domain").items == (plugin.get("domains") or [])


def test_detail_declarations_remain_complete_while_result_cards_stay_compact() -> None:
    # Include a literal with markup punctuation beyond the card limit; it must stay plain text.
    values = [f"item-{n}" for n in range(12)] + ["<last> & final"]
    pages = build_site({"plugins": [{"id": "long-list", "plugin_types": values, "input_files": values}]})
    detail = pages["long-list.html"]
    assert _Chips(detail, "file").items == values
    assert _Chips(detail, "type").items == values
    assert "<last>" not in detail
    assert _Chips(pages["catalog.html"], "type").items == values[:12] + ["…等 13 项"]
