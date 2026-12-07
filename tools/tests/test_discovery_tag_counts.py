# SPDX-License-Identifier: MIT
"""Check the displayed tag counts and keyboard clearing in the actual, offline catalog."""

from __future__ import annotations

import json


def test_tag_counts_predict_visible_cards_and_keep_active_zero_removable(native_discovery_catalog) -> None:
    _, js = native_discovery_catalog
    js("""
      const chips=[...document.querySelectorAll('#tag-filters button')].filter(b=>b.dataset.tagChip);
      const clear=document.querySelector('#tag-filters button');
      const visible=()=>[...document.querySelectorAll('article')].filter(a=>a.getClientRects().length);
      const counts=()=>Object.fromEntries(chips.map(b=>[b.dataset.tagChip,
        [+b.querySelector('.tag-chip-num').textContent,b.disabled]]));
    """)
    # Compare the rendered badges to the tags of the actual, still-unfiltered cards in each scope.
    for kind in ("plugin", "template", "component", "all"):
        js(f"document.querySelector('[data-kind-tab={kind}]').click()")
        badges, rows = json.loads(js("JSON.stringify([counts(),visible().map(a=>JSON.parse(a.dataset.tags))])"))
        assert badges
        for tag, (number, disabled) in badges.items():
            expected = sum(tag in row for row in rows)
            assert (number, disabled) == (expected, expected == 0), (kind, tag)
        # A disabled tag is not an actionable promise. A positive one returns exactly its badge.
        expected = js("""
          var zero=chips.find(b=>b.disabled), before=location.href;
          if(zero)zero.click();
          var stable=(before===location.href), positive=chips.find(b=>!b.disabled);
          var n=positive?+positive.querySelector('.tag-chip-num').textContent:-1;
          if(positive)positive.click();
          stable?n:-2;
        """)
        assert expected >= -1
        if expected >= 0:
            assert js("visible().length") == expected
            assert json.loads(js("JSON.stringify(counts())")) == badges
            js("clear.click()")

    # The active tag stays actionable if another filter empties the result. After unpressing it,
    # keyboard focus must not fall back to the document body when the control becomes disabled.
    assert js("""
      const chosen=chips[0]; chosen.click();
      const q=document.getElementById('q');
      q.value='not-in-catalog-'+'xyz'.repeat(100); q.dispatchEvent(new Event('input'));
      chosen.focus();
      chosen.getAttribute('aria-pressed')==='true'&&!chosen.disabled&&visible().length===0
    """)
    assert js("""
      chosen.click();
      chosen.disabled && document.activeElement===clear && !new URL(location.href).searchParams.has('tag')
        && new URL(location.href).searchParams.get('q')===q.value
    """)
