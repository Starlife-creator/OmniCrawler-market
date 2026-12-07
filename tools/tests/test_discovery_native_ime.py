# SPDX-License-Identifier: MIT
"""Optional real IME event path; the dependency-free Node fixture covers the same contract in CI."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from discovery._pages import _list_page


def test_search_escape_keeps_the_committed_prefix_in_chromium(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6.QtWebEngineWidgets", reason="requires local Qt WebEngine")
    from PySide6.QtCore import QEvent, QEventLoop, Qt, QTimer, QUrl
    from PySide6.QtGui import QInputMethodEvent
    from PySide6.QtTest import QSignalSpy, QTest
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication

    catalog = json.loads((Path(__file__).resolve().parents[2] / "catalog.json").read_bytes())
    html = _list_page(catalog, repo="fixture/market", official=set(), logo="", web_assets=None, site_root_url="")
    csp = (
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        'script-src \'unsafe-inline\'; style-src \'unsafe-inline\'">'
    )
    file = tmp_path / "catalog.html"
    file.write_text(html.replace("<head>", "<head>" + csp, 1), encoding="utf-8")
    app = QApplication.instance() or QApplication([])
    view = QWebEngineView()
    profile = QWebEngineProfile()  # off the record
    page = QWebEnginePage(profile, view)
    view.setPage(page)

    def evaluate(source: str):
        result, loop = [], QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(5000)
        page.runJavaScript(source, 0, lambda value: (result.append(value), loop.quit()))
        if not result:
            loop.exec()
        assert result, "timed out reading the local browser"
        return result[0]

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

    try:
        view.resize(1280, 900)
        view.show()
        loaded = QSignalSpy(page.loadFinished)
        view.load(QUrl.fromLocalFile(str(file)))
        assert (loaded.count() or loaded.wait(10000)) and loaded.at(0)[0]
        view.windowHandle().requestActivate()
        view.focusProxy().setFocus()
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
    finally:
        view.close()
        view.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        profile.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
