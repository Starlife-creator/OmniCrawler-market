"""市场工具链用例的共用夹具。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest


def _can_make_symlink(probe_dir: Path) -> bool:
    target = probe_dir / "probe-target"
    target.write_text("x", encoding="utf-8")
    try:
        (probe_dir / "probe-link").symlink_to(target)
    except (OSError, NotImplementedError):
        return False
    return True


@pytest.fixture
def require_symlink(tmp_path: Path) -> None:
    """本平台无法创建符号链接时跳过用例。

    Windows 未开开发者模式时 `symlink_to` 抛 WinError 1314（客户端没有所需的特权），
    这是权限限制而不是被测代码的缺陷；用运行时探测而不是 `sys.platform` 判断，
    开着开发者模式的 Windows 仍会真正跑这条负样例。
    """
    if not _can_make_symlink(tmp_path):
        pytest.skip("本平台不允许创建符号链接（Windows 需开发者模式或管理员权限）")


@pytest.fixture
def native_discovery_catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Current repository catalog in an off-the-record local WebEngine view with subresources blocked."""
    from discovery._pages import _list_page

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6.QtWebEngineWidgets", reason="requires local Qt WebEngine")
    from PySide6.QtCore import QEvent, QEventLoop, QTimer, QUrl
    from PySide6.QtTest import QSignalSpy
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

    try:
        view.resize(1280, 900)
        view.show()
        loaded = QSignalSpy(page.loadFinished)
        view.load(QUrl.fromLocalFile(str(file)))
        assert (loaded.count() or loaded.wait(10000)) and loaded.at(0)[0]
        view.windowHandle().requestActivate()
        view.focusProxy().setFocus()
        yield view, evaluate
    finally:
        view.close()
        view.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        profile.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
