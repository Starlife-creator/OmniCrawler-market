# SPDX-License-Identifier: MIT
"""A search keyboard user should not have to traverse the tag cloud to inspect a match."""

from __future__ import annotations

import time


def test_tab_from_search_can_focus_first_visible_result_without_opening_it(native_discovery_catalog) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    view, js = native_discovery_catalog
    js("""
      const q=document.querySelector('input[type=search]'), jump=document.getElementById('jump-result');
      function field(id, value){
        const el=document.getElementById(id);
        el.value=value; el.dispatchEvent(new Event(id==='q'?'input':'change'));
      }
      function first(){return [...document.querySelectorAll('article h3 a')].find(a=>a.getClientRects().length);}
      function lastKind(){return [...document.querySelectorAll('section.group:not([hidden])')].pop().dataset.kind;}
      function exposed(a){
        const rect=a.getClientRects()[0];
        return rect && a.contains(document.elementFromPoint(rect.x+rect.width/2, rect.y+rect.height/2));
      }
    """)

    def press(key, until: str) -> None:
        QTest.keyClick(view.focusProxy(), key)
        deadline = time.monotonic() + 3
        while not js(until):
            assert time.monotonic() < deadline, until
            QTest.qWait(10)

    # Real cards only: choose a populated query even if the market inventory changes.
    js("field('q', [...document.querySelectorAll('article')].some(a=>a.dataset.search.includes('pdf'))?'pdf':'')")
    for action, key, size in [
        ("field('sort','order')", Qt.Key.Key_Return, (1280, 750)),
        ("field('sort','version')", Qt.Key.Key_Space, (844, 390)),
        ("field('kind', lastKind()); field('sort','name')", Qt.Key.Key_Return, (375, 750)),
    ]:
        view.resize(*size)
        js(action + "; q.focus()")
        before = js("location.href")
        assert js("Boolean(first()) && document.activeElement===q")
        press(Qt.Key.Key_Tab, "document.activeElement===jump")
        press(key, "document.activeElement===first() && exposed(first())")
        assert js("location.href") == before  # only focus/scroll, not a detail or fragment navigation

    js("q.focus(); field('q','no-match-' + 'xyz'.repeat(100))")
    assert js("!first() && jump.hidden && document.activeElement===q")
    press(Qt.Key.Key_Tab, "document.activeElement===document.getElementById('kind')")
    js("field('q',''); q.focus()")
    press(Qt.Key.Key_Tab, "document.activeElement===jump")
    press(Qt.Key.Key_Return, "document.activeElement===first()")
