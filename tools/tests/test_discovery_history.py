# SPDX-License-Identifier: MIT
"""Browser Back/Forward must restore what the catalog URL promises after using its skip link."""

from __future__ import annotations

import json
import time


def test_fragment_history_restores_rendered_catalog_state(native_discovery_catalog) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    view, js = native_discovery_catalog
    js("""
      const byId=id=>document.getElementById(id);
      const field=(id,value)=>{
        const el=byId(id);
        el.value=value; el.dispatchEvent(new Event(id==='q'?'input':'change'));
      };
      function snapshot(){
        return JSON.stringify({
          url:location.href, q:byId('q').value, kind:byId('kind').value,
          category:byId('cat').value, sort:byId('sort').value, platform:byId('platform').value,
          tags:[...document.querySelectorAll('#tag-filters [aria-pressed="true"]')].map(b=>b.dataset.tagChip),
          links:[...document.querySelectorAll('article h3 a')].filter(a=>a.getClientRects().length)
            .map(a=>a.getAttribute('href')), count:byId('live').textContent
        });
      }
    """)

    def expect_url(url: str) -> None:
        deadline = time.monotonic() + 3
        while js("location.href") != url:
            assert time.monotonic() < deadline, (url, js("location.href"))
            QTest.qWait(10)

    initial = json.loads(js("snapshot()"))
    history_length = js("history.length")
    js("document.querySelector('a.skip').focus()")
    QTest.keyClick(view.focusProxy(), Qt.Key.Key_Return)
    expect_url(initial["url"] + "#main")
    # Use a real catalog card and its declared tag and category rather than hardcoded inventory counts.
    js("""
      const target=[...document.querySelectorAll('article[data-kind=template]')].find(a=>a.querySelector('[data-card-tag]'));
      const id=target.querySelector('.card-id code').textContent;
      field('cat', [...byId('cat').options].find(o=>o.dataset.scope==='template' && o.dataset.category===target.dataset.category).value);
      target.querySelector('[data-card-tag]').click();
      field('sort','name'); field('q',id);
    """)
    filtered = json.loads(js("snapshot()"))
    assert js("target.querySelector('h3 a').getAttribute('href')") in filtered["links"]
    assert 0 < len(filtered["links"]) < len(initial["links"])
    assert filtered["url"] != initial["url"] and filtered["url"].endswith("#main")
    assert js("history.length") == history_length + 1  # filters do not add a step per edit

    view.back()
    expect_url(initial["url"])
    assert json.loads(js("snapshot()")) == initial
    view.forward()
    expect_url(filtered["url"])
    assert json.loads(js("snapshot()")) == filtered
