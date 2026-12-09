# SPDX-License-Identifier: MIT
"""Isolated optional renderer for test_discovery_reflow. Opens only its supplied local fixture."""
from __future__ import annotations

import sys
from pathlib import Path


def main(file: Path) -> int:
    try:
        from PySide6 import QtWebEngineCore as qt_web
        from PySide6.QtCore import QEvent, QEventLoop, QTimer, QUrl
        from PySide6.QtWidgets import QApplication
    except ImportError:
        return 77

    app = QApplication([])
    profile = qt_web.QWebEngineProfile(app)  # Off the record, never the user's browser profile.
    page = qt_web.QWebEnginePage(profile, app)
    loop, timer, docs = QEventLoop(), QTimer(), []
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)

    def ready(content: str) -> None:
        docs.append(content)
        loop.quit()

    page.loadFinished.connect(lambda ok: page.toHtml(ready) if ok else loop.quit())
    timer.start(30000)
    page.load(QUrl.fromLocalFile(str(file)))
    loop.exec()
    timer.stop()
    page.deleteLater()
    app.sendPostedEvents(page, QEvent.Type.DeferredDelete)
    if not docs:
        return 1
    sys.stdout.buffer.write(docs[0].encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]).resolve()))
