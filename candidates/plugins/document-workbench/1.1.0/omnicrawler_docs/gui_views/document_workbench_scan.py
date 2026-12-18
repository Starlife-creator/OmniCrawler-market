"""DocumentWorkbenchView 的「拖放与扫描」域 —— 由 pdf_workbench.py 抽出的 Mixin（P1-3 第二批）。

涵盖文件/目录进入工作台的全部入口：
- ``_browse_dir`` / ``_add_files``：对话框选取目录与文件
- ``_stage_dropped_files`` / ``dragEnterEvent`` / ``dragMoveEvent`` / ``dropEvent``：
  拖放暂存（tests/gui/test_pdf_workbench_dragdrop.py 直调 ``_stage_dropped_files``）
- ``_scan_directory`` / ``_apply_scan_result`` / ``_apply_scan_error``：后台扫描与结果上屏
- ``_format_size``：文件大小格式化

以 Mixin 形式保留 ``self`` 语义，宿主属性与全部调用点不变。
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Qt, Slot
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QFileDialog, QListWidgetItem

from omnicrawler.gui.core.background_worker import BackgroundWorker
from omnicrawler.gui.i18n import _
from omnicrawler.gui.widgets.toast import ToastManager

if TYPE_CHECKING:
    from PySide6.QtWidgets import (
        QLabel,
        QLineEdit,
        QListWidget,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )

    # 类型检查期把宿主视作 QWidget；运行期仍为 object，不改变 DocumentWorkbenchView 的 MRO。
    _Base = QWidget
else:
    _Base = object


@dataclass(frozen=True)
class ScanBatch:
    root: Path
    sources: tuple[dict, ...]
    copied: bool = False


def _read_pdf(path: Path, stop: Callable[[], bool], target: Path | None = None) -> str:
    from contextlib import nullcontext

    if path.is_symlink() or path.is_junction() or not path.is_file():
        raise ValueError(f"无法读取普通 PDF 文件: {path}")
    before = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as src, (target.open("xb") if target else nullcontext()) as dst:
        while block := src.read(1024 * 1024):
            if stop():
                raise InterruptedError
            digest.update(block)
            if dst is not None:
                dst.write(block)
    after = path.stat()
    if (before.st_ino, before.st_size, before.st_mtime_ns) != (
        after.st_ino, after.st_size, after.st_mtime_ns
    ):
        raise ValueError(f"扫描期间文件已变更: {path}")
    return digest.hexdigest()


def _stage(files: list[Path], stop: Callable[[], bool]) -> ScanBatch:
    from omnicrawler.core.runtime_paths import portable_data_root

    store = portable_data_root() / ".omnicrawler" / "document-workbench"
    store.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="drop-", dir=store)).resolve()
    sources = []
    try:
        for path in files:
            if stop():
                raise InterruptedError
            target = root / path.name
            index = 0
            while target.exists():
                index += 1
                target = root / f"{path.stem} ({index}){path.suffix}"
            digest = _read_pdf(path, stop, target)
            sources.append({"file_path": str(target), "sha256": digest, "original_path": str(path)})
        return ScanBatch(root, tuple(sources), copied=True)
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise


class _DocumentScanWorker(BackgroundWorker):
    def __init__(self, selection: Path | list[Path], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._selection = selection

    def work(self) -> ScanBatch:
        from ..pdfx.ingest import load_source_manifest

        if isinstance(self._selection, list):
            return _stage(self._selection, self.isInterruptionRequested)
        root = self._selection.resolve(strict=True)
        manifest = load_source_manifest(root)
        sources = []

        def fail(error: OSError) -> None:
            raise error

        for directory, children, files in root.walk(on_error=fail):
            if self.isInterruptionRequested():
                raise InterruptedError
            children[:] = sorted(name for name in children if not (directory / name).is_junction())
            for name in sorted(files):
                if not name.lower().endswith(".pdf"):
                    continue
                path = directory / name
                digest = _read_pdf(path, self.isInterruptionRequested)
                for meta in manifest.get(path, [{}]):
                    if meta.get("sha256") and meta["sha256"] != digest:
                        raise ValueError(f"来源清单摘要不符: {path}")
                    sources.append({**meta, "file_path": str(path), "sha256": digest})
        return ScanBatch(root, tuple(sources))


class _DocumentScanRelay(QObject):
    """Route one worker's queued terminal signals on the owning window's thread."""

    def __init__(self, view: DocumentScanMixin, worker: _DocumentScanWorker) -> None:
        super().__init__(view)
        self.view = view
        self.worker = worker

    @Slot(object)
    def succeeded(self, batch: ScanBatch) -> None:
        self.view._apply_scan_result(self, batch)

    @Slot(str)
    def failed(self, error: str) -> None:
        self.view._apply_scan_error(self, error)

    @Slot()
    def interrupted(self) -> None:
        self.view._scan_interrupted(self)

    @Slot()
    def finished(self) -> None:
        try:
            self.view._scan_finished(self)
        finally:
            self.deleteLater()


class DocumentScanMixin(_Base):
    """拖放与扫描域：文件入口、拖放暂存与后台扫描。"""

    # ---- 宿主契约：实例属性 ----
    _batch: ScanBatch | None = None
    _scan_relay: _DocumentScanRelay | None = None
    _state: str
    _pdf_files: list[Path]
    _root: QVBoxLayout
    _dir_input: QLineEdit
    _scan_btn: QPushButton
    _scan_status: QLabel
    _file_list: QListWidget
    _file_count_label: QLabel
    _execute_btn: QPushButton
    _scan_worker: _DocumentScanWorker | None
    _close_requested: bool
    _directory_group: QWidget
    _result_group: QWidget
    _cancel_btn: QPushButton
    if TYPE_CHECKING:
        def _finish_close_if_idle(self) -> None: ...
    @Slot()
    def _browse_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, _("选择 PDF 目录"))
        if path:
            self._dir_input.setText(path)
            self._scan_directory()

    @Slot()
    def _add_files(self) -> None:
        """通过文件对话框多选 PDF 文件，暂存后扫描（与拖入文件共用归集逻辑）。"""
        paths, _selected_filter = QFileDialog.getOpenFileNames(
            self,
            _("选择 PDF 文件"),
            "",
            _("PDF 文件 (*.pdf)"),
        )
        if not paths:
            return
        self._begin_scan([Path(p) for p in paths])

    def _stage_dropped_files(self, files: list[Path]) -> Path | None:
        """兼容直接调用。窗口实际入口在扫描线程复制文件。"""
        try:
            return _stage(files, lambda: False).root
        except (OSError, ValueError) as exc:
            ToastManager.instance().error(_(f"无法暂存本批文件: {exc}"))
            return None

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802 — Qt 命名
        """接受含 PDF 文件或目录的拖放。"""
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if not url.isLocalFile():
                    continue
                path = Path(url.toLocalFile())
                if path.is_file() and path.suffix.lower() == ".pdf":
                    event.acceptProposedAction()
                    return
                if path.is_dir():
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802 — Qt 命名
        """dragEnter 已校验类型，此处统一放行以维持拖放视觉反馈。"""
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802 — Qt 命名
        """拖入目录 → 直接扫描；拖入 PDF 文件 → 暂存后扫描。"""
        if self._state in {"scanning", "running"}:
            event.ignore()
            return
        pdf_files: list[Path] = []
        dir_dropped: Path | None = None
        for url in event.mimeData().urls():
            if not url.isLocalFile():
                continue
            path = Path(url.toLocalFile())
            if path.is_file() and path.suffix.lower() == ".pdf":
                pdf_files.append(path)
            elif path.is_dir() and dir_dropped is None:
                dir_dropped = path

        if dir_dropped is not None:
            self._dir_input.setText(str(dir_dropped))
            event.acceptProposedAction()
            self._scan_directory()
            return

        if pdf_files:
            self._begin_scan(pdf_files)
            event.acceptProposedAction()
            return

        event.ignore()

    @Slot()
    def _scan_directory(self) -> None:
        if self._scan_worker is not None or self._state == "running" or self._close_requested:
            return
        dir_path = self._dir_input.text().strip()
        if not dir_path:
            self._scan_status.setText(_("请先选择或输入目录路径"))
            return

        p = Path(dir_path).expanduser()
        if not p.is_dir():
            self._scan_status.setText(_(f"目录不存在: {dir_path}"))
            return

        self._begin_scan(p)

    def _begin_scan(self, selection: Path | list[Path]) -> None:
        if self._scan_worker is not None or self._state == "running" or self._close_requested:
            return
        self._batch = None
        self._result_group.setVisible(False)
        self._state = "scanning"
        self._pdf_files = []
        self._file_list.clear()
        self._execute_btn.setEnabled(False)
        self._directory_group.setEnabled(False)
        self._cancel_btn.setVisible(True)
        self._cancel_btn.setEnabled(True)
        self._scan_btn.setEnabled(False)
        self._scan_status.setText(_("正在扫描..."))

        # S3.1.1：目录扫描移入后台线程（大目录 rglob 不冻结界面）
        worker = _DocumentScanWorker(selection, parent=self)
        relay = _DocumentScanRelay(self, worker)
        self._scan_worker = worker
        self._scan_relay = relay
        worker.succeeded.connect(relay.succeeded, Qt.ConnectionType.QueuedConnection)
        worker.failed.connect(relay.failed, Qt.ConnectionType.QueuedConnection)
        worker.interrupted.connect(relay.interrupted, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(relay.finished, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _owns_scan(self, relay: _DocumentScanRelay) -> bool:
        return self._scan_relay is relay and self._scan_worker is relay.worker

    def _accept_scan_terminal(self, relay: _DocumentScanRelay) -> bool:
        return self._owns_scan(relay) and self._state == "scanning" and not self._close_requested

    def _apply_scan_result(self, relay: _DocumentScanRelay, batch: ScanBatch) -> None:
        if not self._accept_scan_terminal(relay):
            return
        self._batch = batch
        self._dir_input.setText(str(batch.root))
        pdfs = list(dict.fromkeys(Path(item["file_path"]) for item in batch.sources))
        self._pdf_files = pdfs
        self._file_list.clear()

        total_size = 0
        for pdf in pdfs:
            try:
                size = pdf.stat().st_size
            except OSError:
                size = 0
            total_size += size
            size_str = self._format_size(size)
            item = QListWidgetItem(f"  {pdf.name}  ({size_str})")
            item.setToolTip(str(pdf))
            self._file_list.addItem(item)

        count = len(pdfs)
        size_str = self._format_size(total_size)
        self._file_count_label.setText(_(f"共 {count} 个 PDF 文件，总计 {size_str}"))

        if count == 0:
            self._scan_status.setText(_("未找到 PDF 文件，请检查目录路径"))
            self._execute_btn.setEnabled(False)
            self._state = "idle"
        else:
            self._scan_status.setText(_(f"扫描完成 — {count} 个 PDF 文件已就绪"))
            self._execute_btn.setEnabled(True)
            self._state = "ready"
        self._scan_btn.setEnabled(True)

    def _apply_scan_error(self, relay: _DocumentScanRelay, error: str) -> None:
        if not self._accept_scan_terminal(relay):
            return
        self._scan_status.setText(_(f"扫描失败: {error}"))
        self._state = "idle"
        self._scan_btn.setEnabled(True)

    def _scan_interrupted(self, relay: _DocumentScanRelay) -> None:
        if not self._accept_scan_terminal(relay):
            return
        self._state = "idle"
        self._scan_status.setText(_("扫描已取消"))

    def _scan_finished(self, relay: _DocumentScanRelay) -> None:
        if not self._owns_scan(relay):
            return
        self._scan_relay = None
        self._scan_worker = None
        if self._state == "scanning":
            self._state = "idle"
            self._batch = None
            self._pdf_files.clear()
            self._file_list.clear()
            self._file_count_label.clear()
            self._execute_btn.setEnabled(False)
            if not self._close_requested:
                self._scan_status.setText(_("扫描未返回可确认结果；请重新扫描"))
        self._directory_group.setEnabled(True)
        self._scan_btn.setEnabled(True)
        self._cancel_btn.setVisible(False)
        self._cancel_btn.setEnabled(True)
        self._finish_close_if_idle()

    @staticmethod
    def _format_size(size: int) -> str:
        if size < 1024:
            return f"{size} B"
        elif size < 1024 * 1024:
            return f"{size / 1024:.1f} KB"
        elif size < 1024 * 1024 * 1024:
            return f"{size / (1024 * 1024):.1f} MB"
        else:
            return f"{size / (1024 * 1024 * 1024):.2f} GB"
