# SPDX-License-Identifier: MIT
"""Optional real IME event path; the dependency-free Node fixture covers the same contract in CI."""

from __future__ import annotations

import json
import time


def test_search_escape_keeps_the_committed_prefix_in_chromium(native_discovery_catalog) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QInputMethodEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    view, evaluate = native_discovery_catalog

    def ime(draft: str, commit: str | None = None) -> None:
        event = QInputMethodEvent(draft, [])
        if commit is not None:
            event.setCommitString(commit)
        QApplication.sendEvent(view.focusProxy(), event)

    def check(text: str, query: str | None) -> None:
        # Wait for the browser's input event, then inspect visible detail links and the share URL.
        # Expected links are data-driven; catalog additions/removals must not invalidate this test.
        snapshot = f"""JSON.stringify({{
          value: q.value, query: new URL(location.href).searchParams.get('q'),
          visible: [...document.querySelectorAll('article:not([hidden]) h3 a')].map(a=>a.href),
          expected: [...document.querySelectorAll('article')].filter(a=>a.dataset.search.includes({json.dumps(query or "")}))
            .map(a=>a.querySelector('h3 a').href),
          status: document.getElementById('live').textContent, total: document.querySelectorAll('article').length
        }})"""
        deadline = time.monotonic() + 4
        while True:
            state = json.loads(evaluate(snapshot))
            if state["value"] == text or time.monotonic() >= deadline:
                break
            QTest.qWait(10)
        assert state["value"] == text
        assert state["query"] == query
        assert state["visible"] == state["expected"]
        assert state["status"] == f"显示 {len(state['expected'])} / {state['total']}"

    evaluate("const q=document.getElementById('q'); q.focus();")
    # Real native composition, real Escape, and a real cancellation from the input method.
    ime("", "开放")
    check("开放", "开放")
    ime("shu")
    check("开放shu", "开放")
    QTest.keyClick(view.focusProxy(), Qt.Key.Key_Escape)
    ime("")
    check("开放", "开放")
    ime("shu")
    ime("", "数据")
    check("开放数据", "开放数据")
    QTest.keyClick(view.focusProxy(), Qt.Key.Key_Escape)
    check("", None)
