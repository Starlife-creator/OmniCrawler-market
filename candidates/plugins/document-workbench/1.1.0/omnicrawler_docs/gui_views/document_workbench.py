"""文档工作台 — 扫描、解析、OCR、抽取一条龙。

Phase 2 落地：选目录 → 扫描 PDF → 选模板 → 异步执行全流程。
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import urllib.parse
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from yaml import YAMLError

from omnicrawler.gui.design_system import FONT_FAMILY_MONO, RADIUS, ThemeManager, scaled_font_px
from omnicrawler.gui.i18n import _

from .document_workbench_logic import _PDF_TEMPLATES
from .document_workbench_logic import (
    _collect_failures as _collect_failures,
)
from .document_workbench_result import DocumentResultMixin
from .document_workbench_scan import DocumentScanMixin, _DocumentScanWorker
from .document_workbench_worker import _DocumentPipelineWorker


# ── 视图 ──────────────────────────────────────────────────────────
class DocumentWorkbenchView(DocumentResultMixin, DocumentScanMixin, QWidget):
    """PDF 批量处理工作台。

    状态机: idle → scanning → ready → running → done
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pending_request = ""
        self.setObjectName("pdfWorkbench")
        self.setAccessibleName(_("文档工作台"))
        # P1-4：启用拖放，支持拖入 PDF 文件或目录直接进入批量处理流程
        self.setAcceptDrops(True)

        self._state = "idle"          # idle | scanning | ready | running | done
        self._pdf_files: list[Path] = []
        self._worker: _DocumentPipelineWorker | None = None
        self._scan_worker: _DocumentScanWorker | None = None
        self._close_requested = False
        self._temp_dir: str | None = None
        self._confirmed_project: str | None = None
        self._displayed_confirmed_generation: str | None = None
        self._legacy_ocr_checked = True

        self._setup_ui()
        self._apply_style()
        ThemeManager.instance().theme_changed.connect(self._apply_style)

    # ── UI 搭建 ────────────────────────────────────────────────
    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 - Qt override
        if not any(
            worker is not None and worker.isRunning() for worker in (self._scan_worker, self._worker)
        ):
            self._close_requested = False
        super().showEvent(event)

    def set_pending_request(self, request: str) -> None:
        """接收首页自然语言入口带来的需求原文（§A-27）。

        以前首页把需求写进一个**无人读取**的 widget property，于是「请前往 文档工作台」
        这条指引是死胡同：用户跳过来后，系统不记得他说过什么。
        """
        self._pending_request = request.strip()
        status = getattr(self, "_scan_status", None)
        if status is not None and self._pending_request:
            status.setText(_("来自首页的需求：{0}").format(self._pending_request))

    def _resolve_ocr_backend(self) -> tuple[str, str, str]:
        """解析本机实际可用的 OCR 后端，返回 ``(backend, component, reason)``。

        条目 3.2：GUI 此前写死 ``ocr_backend="paddle"``，导致
        ① Standard 版用户装好组件也用不上；② 只有 Tesseract 的机器被判"不可用"。

        顺序与 ``pdfx.ocr.resolve_auto_ocr_backend`` 保持一致：
        已安装组件 → Paddle → Tesseract → none（带可操作原因）。
        """
        # 1) 已安装的 OCR 组件优先（受信、自带运行时，不受宿主依赖影响）
        try:
            from ..pdfx.component_ocr import native_candidates
            candidates = native_candidates()
        except (OSError, RuntimeError, ValueError, PermissionError):
            candidates = []
        if candidates:
            engine, component = candidates[0]
            return engine, component, ""

        from ..pdfx.ocr import resolve_auto_ocr_backend
        backend, reason = resolve_auto_ocr_backend()
        return backend, "", reason

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(16)

        # 标题
        title = QLabel(_("文档工作台"))
        title.setObjectName("homeTitle")
        root.addWidget(title)

        subtitle = QLabel(_("选择 PDF 目录或拖入 PDF 文件，一键完成扫描 → 解析 → OCR → 抽取 → 导出全流程"))
        subtitle.setObjectName("sectionSubtitle")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        confirm_row = QHBoxLayout()
        self._confirm_project_btn = QPushButton(_("打开确认项目…"))
        self._confirm_project_btn.clicked.connect(self._choose_confirmed_project)
        confirm_row.addWidget(self._confirm_project_btn)
        self._leave_confirmed_btn = QPushButton(_("回到普通模式"))
        self._leave_confirmed_btn.clicked.connect(self._leave_confirmed_mode)
        confirm_row.addWidget(self._leave_confirmed_btn)
        self._confirmed_status_btn = QPushButton(_("查看当前确认"))
        self._confirmed_status_btn.clicked.connect(self._select_current_confirmed)
        confirm_row.addWidget(self._confirmed_status_btn)
        self._confirmed_previous_btn = QPushButton(_("打开上一确认批（只读）"))
        self._confirmed_previous_btn.clicked.connect(self._show_previous_confirmed)
        confirm_row.addWidget(self._confirmed_previous_btn)
        self._confirmed_review_btn = QPushButton(_("应用确认代复核…"))
        self._confirmed_review_btn.clicked.connect(self._review_confirmed_project)
        confirm_row.addWidget(self._confirmed_review_btn)
        self._confirmed_label = QLabel("")
        self._confirmed_label.setWordWrap(True)
        confirm_row.addWidget(self._confirmed_label, 1)
        root.addLayout(confirm_row)

        # ── 区域 1: 目录选择 ──
        dir_group = QGroupBox(_("1. 选择 PDF 目录"))
        self._directory_group = dir_group
        dir_layout = QVBoxLayout(dir_group)
        dir_layout.setSpacing(8)

        dir_row = QHBoxLayout()
        self._dir_input = QLineEdit()
        self._dir_input.setPlaceholderText(_("例如：D:\\合同文件\\2024"))
        self._dir_input.setReadOnly(False)
        dir_row.addWidget(self._dir_input, 1)

        browse_btn = QPushButton(_("浏览..."))
        browse_btn.clicked.connect(self._browse_dir)
        dir_row.addWidget(browse_btn)

        # P1-4：直接添加 PDF 文件（不限于整目录），与拖放共用暂存逻辑
        add_files_btn = QPushButton(_("添加文件..."))
        add_files_btn.clicked.connect(self._add_files)
        dir_row.addWidget(add_files_btn)

        self._scan_btn = QPushButton(_("扫描 PDF 文件"))
        self._scan_btn.setProperty("primary", True)
        self._scan_btn.clicked.connect(self._scan_directory)
        dir_row.addWidget(self._scan_btn)

        dir_layout.addLayout(dir_row)
        self._scan_status = QLabel("")
        self._scan_status.setObjectName("mutedLabel")
        dir_layout.addWidget(self._scan_status)
        root.addWidget(dir_group)

        # ── 区域 2: PDF 列表 + 模板选择 (QSplitter) ──
        content_splitter = QSplitter()
        content_splitter.setOrientation(Qt.Orientation.Horizontal)

        # 左栏: PDF 文件列表
        file_panel = QFrame()
        file_panel.setProperty("card", True)
        file_layout = QVBoxLayout(file_panel)
        file_layout.setContentsMargins(12, 12, 12, 12)

        file_header = QLabel(_("PDF 文件列表"))
        file_header.setObjectName("sectionSubtitle")
        file_layout.addWidget(file_header)

        self._file_list = QListWidget()
        self._file_list.setAlternatingRowColors(True)
        self._file_list.setMinimumWidth(250)
        file_layout.addWidget(self._file_list, 1)

        self._file_count_label = QLabel("")
        self._file_count_label.setObjectName("mutedLabel")
        file_layout.addWidget(self._file_count_label)

        content_splitter.addWidget(file_panel)

        # 右栏: 模板 + 选项
        config_panel = QFrame()
        config_panel.setProperty("card", True)
        config_layout = QVBoxLayout(config_panel)
        config_layout.setContentsMargins(12, 12, 12, 12)

        cfg_header = QLabel(_("2. 选择处理模板"))
        cfg_header.setObjectName("sectionSubtitle")
        config_layout.addWidget(cfg_header)

        self._template_combo = QComboBox()
        for _i, t in enumerate(_PDF_TEMPLATES):
            self._template_combo.addItem(f"{t['name']} — {t['desc']}", t["id"])
        config_layout.addWidget(self._template_combo)
        review_btn = QPushButton(_("版式预览与校正..."))
        review_btn.clicked.connect(self._review_layout)
        config_layout.addWidget(review_btn)

        config_layout.addSpacing(12)

        # OCR 选项
        self._ocr_checkbox = QCheckBox(_("启用 OCR（扫描件/图片 PDF 建议开启）"))
        self._ocr_checkbox.setChecked(True)
        config_layout.addWidget(self._ocr_checkbox)
        self._ocr_pages_input = QLineEdit()
        self._ocr_pages_input.setAccessibleName(_("OCR 页码"))
        self._ocr_pages_input.setPlaceholderText(_("仅 OCR 页码：如 2,4；每份 PDF 同一页码，留空处理全部待识别页"))
        self._ocr_checkbox.toggled.connect(self._ocr_pages_input.setEnabled)
        config_layout.addWidget(self._ocr_pages_input)

        config_layout.addSpacing(16)

        # 执行按钮
        btn_row = QHBoxLayout()
        self._execute_btn = QPushButton(_("▶ 开始处理"))
        self._execute_btn.setProperty("primary", True)
        self._execute_btn.setMinimumHeight(36)
        self._execute_btn.clicked.connect(self._execute)
        self._execute_btn.setEnabled(False)
        btn_row.addWidget(self._execute_btn, 1)

        self._cancel_btn = QPushButton(_("取消"))
        self._cancel_btn.clicked.connect(self._cancel)
        self._cancel_btn.setVisible(False)
        btn_row.addWidget(self._cancel_btn)

        config_layout.addLayout(btn_row)

        # 进度
        self._progress_bar = QProgressBar()
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setValue(0)
        self._progress_bar.setVisible(False)
        config_layout.addWidget(self._progress_bar)

        self._stage_label = QLabel("")
        self._stage_label.setObjectName("mutedLabel")
        self._stage_label.setVisible(False)
        config_layout.addWidget(self._stage_label)

        config_layout.addStretch()

        content_splitter.addWidget(config_panel)
        content_splitter.setStretchFactor(0, 3)
        content_splitter.setStretchFactor(1, 2)
        root.addWidget(content_splitter, 1)

        # ── 区域 3: 结果输出 ──
        self._result_group = QGroupBox(_("处理结果"))
        self._result_group.setVisible(False)
        result_layout = QVBoxLayout(self._result_group)

        self._result_text = QTextEdit()
        self._result_text.setReadOnly(True)
        self._result_text.setMaximumHeight(150)
        result_layout.addWidget(self._result_text)

        result_btn_row = QHBoxLayout()
        open_output_btn = QPushButton(_("打开输出目录"))
        open_output_btn.clicked.connect(self._open_output_dir)
        result_btn_row.addWidget(open_output_btn)

        open_excel_btn = QPushButton(_("打开 Excel"))
        open_excel_btn.clicked.connect(self._open_excel)
        result_btn_row.addWidget(open_excel_btn)

        reset_btn = QPushButton(_("重新开始"))
        reset_btn.clicked.connect(self._reset)
        result_btn_row.addWidget(reset_btn)
        result_btn_row.addStretch()
        result_layout.addLayout(result_btn_row)

        root.addWidget(self._result_group)
        self._refresh_mode_controls()

    # ── 样式 ───────────────────────────────────────────────────
    def _apply_style(self, *_args: Any) -> None:
        t = ThemeManager.instance().tokens
        self.setStyleSheet(f"""
            QLabel#homeTitle {{
                font-size: {scaled_font_px("heading")}px;
                font-weight: 700;
                color: {t.text};
            }}
            QLabel#sectionSubtitle {{
                font-size: {scaled_font_px("body")}px;
                color: {t.text};
                font-weight: 600;
            }}
            QLabel#mutedLabel {{
                font-size: {scaled_font_px("small")}px;
                color: {t.muted};
            }}
            QListWidget {{
                border: 1px solid {t.border};
                border-radius: {RADIUS["sm"]}px;
                padding: 4px;
                background: {t.surface};
            }}
            QListWidget::item {{
                padding: 4px 8px;
                border-radius: 4px;
            }}
            QListWidget::item:selected {{
                background: {t.primary}22;
                color: {t.text};
            }}
            QTextEdit {{
                border: 1px solid {t.border};
                border-radius: {RADIUS["sm"]}px;
                padding: 8px;
                background: {t.surface};
                font-family: {FONT_FAMILY_MONO};
                font-size: {scaled_font_px("small")}px;
            }}
        """)

    # ── 目录浏览 ──────────────────────────────────────────────

    # ── P1-4：添加文件与拖放 ─────────────────────────────────


    # ── 拖放事件 ─────────────────────────────────────────────


    # ── 扫描目录 ──────────────────────────────────────────────


    # ── 执行 ───────────────────────────────────────────────────
    @Slot()
    def _review_layout(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        from .pdf_layout_review import DocumentLayoutReviewDialog

        index = self._file_list.currentRow()
        path = self._pdf_files[index] if 0 <= index < len(self._pdf_files) else None
        if path is None:
            selected, _filter = QFileDialog.getOpenFileName(self, _("选择待校正 PDF"), "", "PDF (*.pdf)")
            if not selected:
                return
            path = Path(selected)
        dialog = DocumentLayoutReviewDialog(path, self)
        dialog.show()
        dialog._load()

    def _confirmed_busy(self) -> bool:
        return self._state in {"running", "scanning"} or any(
            w is not None and w.isRunning() for w in (self._worker, self._scan_worker)
        )

    def _refresh_mode_controls(self, busy: bool = False) -> None:
        enabled = self._confirmed_project is not None
        self._confirm_project_btn.setEnabled(not busy)
        self._leave_confirmed_btn.setEnabled(enabled and not busy)
        self._confirmed_status_btn.setEnabled(enabled and not busy)
        self._confirmed_previous_btn.setEnabled(enabled and not busy)
        self._confirmed_review_btn.setEnabled(enabled and not busy)
        self._template_combo.setEnabled(not enabled and not busy)
        self._ocr_checkbox.setEnabled(not enabled and not busy)
        self._ocr_pages_input.setEnabled(not enabled and not busy and self._ocr_checkbox.isChecked())

    @Slot()
    def _choose_confirmed_project(self) -> None:
        from ..pdfx.confirmed_generation import confirmed_project_input

        if self._confirmed_busy():
            return
        selected, _filter = QFileDialog.getOpenFileName(
            self, _("选择现有 PDF 项目配置"), "", "YAML (*.yaml *.yml)"
        )
        if not selected:
            return
        try:
            input_dir = confirmed_project_input(selected)
        except (OSError, ValueError, RuntimeError, YAMLError, KeyError, TypeError):
            self._confirmed_label.setText(_("所选配置不适用于确认模式；未切换项目"))
            return
        if self._confirmed_project is None:
            self._legacy_ocr_checked = self._ocr_checkbox.isChecked()
        self._confirmed_project = selected
        self._displayed_confirmed_generation = None
        self._temp_dir = None
        self._batch = None
        self._pdf_files.clear()
        self._file_list.clear()
        self._file_count_label.clear()
        self._dir_input.setText(str(input_dir))
        self._scan_status.setText(_("请扫描本项目输入目录，或拖入该目录内的 PDF"))
        self._state = "idle"
        self._execute_btn.setEnabled(False)
        self._ocr_checkbox.setChecked(False)
        self._refresh_mode_controls()
        self._result_text.setText(_("已选择确认项目；本次没有发起处理"))
        self._show_confirmed_status()

    @Slot()
    def _leave_confirmed_mode(self) -> None:
        if self._confirmed_busy() or self._confirmed_project is None:
            return
        self._confirmed_project = None
        self._displayed_confirmed_generation = None
        self._temp_dir = None
        # A confirmed selection was made for local-only processing, not for
        # the legacy execution policy. The visible directory is just a hint.
        self._batch = None
        self._pdf_files.clear()
        self._file_list.clear()
        self._file_count_label.clear()
        self._state = "idle"
        self._execute_btn.setEnabled(False)
        self._scan_status.setText(_("已退出确认模式；请重新扫描或选择 PDF 再执行"))
        self._ocr_checkbox.setChecked(self._legacy_ocr_checked)
        self._confirmed_label.clear()
        self._result_group.hide()
        self._refresh_mode_controls()

    @Slot()
    def _select_current_confirmed(self) -> None:
        self._show_confirmed_status(select_for_output=True)

    @Slot()
    def _show_confirmed_status(self, *, select_for_output: bool = False) -> None:
        if self._confirmed_project is None or self._confirmed_busy():
            return
        state = self._read_confirmed_view()
        if state is None:
            return
        if state["status"] == "confirmed":
            summary = state["summary"]
            self._confirmed_label.setText(
                _("当前确认代 {0} · {1} 条记录 · {2} 条待复核").format(
                    state["generation"], summary["records"], summary["needs_review"]
                )
            )
            if select_for_output:
                self._displayed_confirmed_generation = state["generation"]
                self._result_text.setText(_("已选择项目当前确认代 {0}").format(state["generation"]))
            if not state["config_matches"]:
                self._confirmed_label.setText(
                    self._confirmed_label.text() + _("（配置已变更，旧代只读）")
                )
        else:
            self._confirmed_label.setText(_("当前项目没有已确认的交付"))
        self._result_group.show()

    @Slot()
    def _show_previous_confirmed(self) -> None:
        project = self._confirmed_project
        if project is None or self._confirmed_busy():
            return
        from ..pdfx.confirmed_generation import confirmed_previous_preview

        try:
            state = confirmed_previous_preview(project)
        except (OSError, ValueError, RuntimeError, sqlite3.Error, YAMLError, KeyError, TypeError):
            message = _("没有可核验的上一确认批；未打开任何结果")
        else:
            summary = state["summary"]
            message = _("上一确认代 {0}（只读）").format(state["generation"])
            message += "\n" + _("打开时当前确认代：{0}").format(state["current_generation"])
            message += "\n" + _("{0} 条记录 · {1} 条待复核").format(
                summary["records"], summary["needs_review"]
            )
            if not state["config_matches"]:
                message += "\n" + _("历史配置与当前项目配置不同")
            excerpt = summary["csv_excerpt"]
            if excerpt is None:
                message += "\n" + _("结果表较大，此处仅显示已核验摘要")
            else:
                message += "\n\n" + _("结果表预览（只读）") + "\n" + excerpt
                if summary["excerpt_truncated"]:
                    message += "\n" + _("预览已截断，不代表完整结果表")

        dialog = QDialog(self)
        dialog.setWindowTitle(_("上一确认批（只读）"))
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit(dialog)
        text.setReadOnly(True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        text.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        text.setAcceptDrops(False)
        text.setPlainText(message)
        layout.addWidget(text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=dialog)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(680, 360)
        dialog.open()

    @Slot()
    def _review_confirmed_project(self) -> None:
        from ..pdfx.confirmed_generation import review_confirmed

        project = self._confirmed_project
        expected = self._displayed_confirmed_generation
        if project is None or self._confirmed_busy() or self._close_requested:
            return
        state = self._read_confirmed_view()
        if not state or state["status"] != "confirmed" or not state["config_matches"]:
            self._result_text.setText(_("没有与现有配置匹配的确认代，未提交复核"))
            self._result_group.show()
            return
        if expected is None or state["generation"] != expected:
            self._confirmed_label.setText(_("请先点击“查看当前确认”明确选择本窗的复核代；未提交复核"))
            self._result_group.show()
            return
        sheet, _filter = QFileDialog.getOpenFileName(
            self, _("选择填写后的复核表"), "", "CSV/XLSX (*.csv *.xlsx)"
        )
        if not sheet or self._close_requested:
            return
        # The file dialog runs its own event loop. Never adopt a newer project or
        # generation while that dialog is open; the service also checks the CAS.
        if (self._confirmed_project != project or self._displayed_confirmed_generation != expected
                or self._confirmed_busy()):
            self._confirmed_label.setText(_("本窗的确认项目或代次已变化；未提交复核"))
            self._result_group.show()
            return
        try:
            result = review_confirmed(project, sheet, expected)
        except (OSError, ValueError, RuntimeError, sqlite3.Error, KeyError, TypeError, YAMLError, BadZipFile):
            self._result_text.setText(_("复核未应用。请核对当前确认代、配置和复核表"))
        else:
            self._displayed_confirmed_generation = result["confirmed_generation"]
            self._result_text.setText(
                _("复核确认代 {0}").format(result["confirmed_generation"])
            )
        self._show_confirmed_status()

    def _execute(self) -> None:
        if self._scan_worker is not None or self._close_requested:
            return
        if self._state not in {"ready", "done", "idle"} or not self._pdf_files:
            return
        if self._worker is not None and self._worker.isRunning():
            return

        template_id = self._template_combo.currentData()
        run_ocr = self._confirmed_project is None and self._ocr_checkbox.isChecked()
        ocr_pages = None
        if run_ocr and self._ocr_pages_input.text().strip():
            try:
                parts = self._ocr_pages_input.text().replace("，", ",").split(",")
                if len(parts) > 2000 or any(not part.strip().isascii() or not part.strip().isdecimal() for part in parts):
                    raise ValueError("invalid page list")
                ocr_pages = sorted({int(part.strip()) for part in parts})
                if any(page < 1 for page in ocr_pages):
                    raise ValueError("invalid page number")
            except ValueError:
                QMessageBox.warning(self, _("OCR 页码无效"), _("请输入以逗号分隔的正整数页码；最多2000项。"))
                return
        batch = self._batch
        input_dir = self._dir_input.text().strip()
        if batch is None or input_dir != str(batch.root):
            self._scan_status.setText(_("目录已更改，请重新扫描后再执行"))
            return

        if run_ocr:
            # 条目 3.2：按**实际可用后端**判定，不再写死 paddleocr。
            # 顺序：已安装组件 → Paddle → Tesseract（与 pdfx 的 auto 解析同源）。
            ocr_backend, ocr_component, reason = self._resolve_ocr_backend()
            if ocr_backend == "none":
                reply = QMessageBox.question(
                    self, _("OCR 不可用"),
                    _("未检测到可用的 OCR 后端（组件 / PaddleOCR / Tesseract 均不可用）。\n\n")
                    + (reason or "")
                    + _("\n\n是否仍继续（本次仅规则抽取，不执行 OCR）？"),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes,
                )
                if reply != QMessageBox.StandardButton.Yes:
                    return
                run_ocr = False
        else:
            ocr_backend, ocr_component = "none", ""

        self._state = "running"
        self._directory_group.setEnabled(False)
        self._execute_btn.setVisible(False)
        self._cancel_btn.setVisible(True)
        self._scan_btn.setEnabled(False)
        self._template_combo.setEnabled(False)
        self._ocr_checkbox.setEnabled(False)
        self._result_group.setVisible(False)

        self._progress_bar.setVisible(True)
        self._progress_bar.setValue(0)
        self._stage_label.setVisible(True)
        self._stage_label.setText(_("正在准备..."))

        self._refresh_mode_controls(busy=True)
        if self._confirmed_project is not None:
            sources = [
                {**item, "file_path": item["original_path"] if batch.copied else item["file_path"]}
                for item in batch.sources
            ]
            self._start_pipeline(self._confirmed_project, sources, False, None, confirmed=True)
            return

        # C50：PDF 正文外发第三方 AI 前一次性确认（目标域名 + 预计文本量）
        ai_egress_ok = self._confirm_pdf_ai_egress()
        if ai_egress_ok:
            # 用户本次放行：清除上一次拒绝留下的进程级禁用标记，强制按当前配置桥接
            os.environ.pop("PDFX_LLM_PROVIDER", None)
        # 将 GUI 已配置的 AI 密钥桥接为 PDF 子系统所需的 PDFX_LLM_* 变量
        self._inject_pdf_llm_env()
        if not ai_egress_ok:
            # 用户拒绝外发 → 本次强制关闭 LLM，仅规则抽取
            os.environ["PDFX_LLM_PROVIDER"] = "disabled"

        # 每次执行独占项目，旧批次和其他窗口的复核、产物始终保留。
        from omnicrawler.core.runtime_paths import portable_data_root

        persistent_root = portable_data_root() / ".omnicrawler" / "document-workbench"
        self._temp_dir = None
        try:
            persistent_root.mkdir(parents=True, exist_ok=True)
            self._temp_dir = tempfile.mkdtemp(prefix="task-", dir=persistent_root)
        except OSError as exc:
            self._on_failed(str(exc))
            return
        work_dir = os.path.join(self._temp_dir, "work")
        output_dir = os.path.join(self._temp_dir, "output")
        config_path = os.path.join(self._temp_dir, "project.yaml")

        try:
            from ..pdfx.project import create_project_config

            create_project_config(
                template_path=template_id,
                destination=config_path,
                project_name=_("文档工作台任务"),
                input_dir=input_dir,
                work_dir=work_dir,
                output_dir=output_dir,
                # 条目 3.2：用前面解析出的真实后端，不再写死 paddle。
                # 已装组件时同时传 ocr_component，走受信组件运行时。
                ocr_backend=ocr_backend if run_ocr else "none",
                ocr_component=ocr_component if run_ocr else "",
            )
        except Exception as exc:
            try:
                from ..pdfx.utils import atomic_write_json

                root = Path(self._temp_dir)
                atomic_write_json(root / "batch.json", {
                    "batch": root.name, "sources": list(batch.sources), "status": "failed",
                    "stage": "configuration", "error": str(exc),
                })
            except Exception as write_error:
                self._on_failed(_(f"创建项目配置失败: {exc}，回执写入失败: {write_error}"))
                return
            self._on_failed(_(f"创建项目配置失败: {exc}"))
            return

        self._start_pipeline(config_path, list(batch.sources), run_ocr, ocr_pages)

    def _start_pipeline(self, config_path, sources, run_ocr, ocr_pages, *, confirmed=False):
        self._worker = _DocumentPipelineWorker(
            config_path, selected_sources=sources, run_ocr=run_ocr, ocr_pages=ocr_pages,
            confirmed=confirmed, parent=self,
        )
        self._worker.stage_started.connect(self._on_stage_started)
        self._worker.stage_finished.connect(self._on_stage_finished)
        self._worker.warnings_received.connect(self._on_warnings)
        self._worker.progress.connect(self._progress_bar.setValue)
        self._worker.document_progress.connect(self._on_document_progress)
        self._worker.all_done.connect(self._on_done)
        self._worker.failed.connect(self._on_failed)
        self._worker.finished.connect(self._finish_close_if_idle)
        self._worker.finished.connect(self._show_confirmed_status)
        self._worker.start()

    def _confirm_pdf_ai_egress(self) -> bool:
        """C50：PDF 正文外发第三方 AI 前一次性确认。

        返回 True 表示放行（AI 未启用/本地模型/无密钥时无需确认直接放行）。
        """
        main = self.window()
        loader = getattr(main, "_load_ai_config_from_env", None)
        if loader is None:
            return True
        try:
            ai_config = loader()
        except Exception:
            return True
        provider = ai_config.get("providers", {}).get("default", {})
        if ai_config.get("mode") != "enabled" or not isinstance(provider, dict):
            return True  # AI 未启用无需确认
        # C37：隐私开关 — PDF 正文外发被禁用时直接拒绝 AI 外发，回退规则抽取
        try:
            from omnicrawler.core.ai_env import load_ai_privacy

            privacy = load_ai_privacy(getattr(main, "_project_root", None))
        except Exception:
            privacy = {}
        if not privacy.get("allow_pdf_content", True):
            QMessageBox.information(
                self,
                _("PDF 内容 AI 已禁用"),
                _("按隐私设置，PDF 正文不会发送到任何 AI 服务。本次将仅使用本地规则抽取。"),
            )
            return False
        base_url = str(provider.get("base_url", "") or "")
        credential = str(provider.get("api" + "_key", "") or "")
        is_local = "127.0.0.1" in base_url or "localhost" in base_url
        if not credential and not is_local:
            return True  # 无密钥不会实际外发
        char_count = sum(path.stat().st_size for path in self._pdf_files if path.is_file())
        host = urllib.parse.urlsplit(base_url).netloc or base_url
        reply = QMessageBox.question(
            self,
            _("PDF 内容外发确认"),
            _("将把 PDF 正文发送到外部 AI 服务：\n\n目标: {0}\n预计文本量: 约 {1} 字符\n\n" +

              _("仅在确认信任该服务后继续。拒绝后将使用规则抽取。")).format(host, char_count),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _inject_pdf_llm_env(self) -> None:
        """将 GUI 的 AI 配置桥接为 PDF 子系统期望的 PDFX_LLM_* 环境变量。

        根因：GUI 的 AI 服务中心写入 OMNICRAWL_AI_API_KEY，而 PDF 模板
        （generic_template.yaml 等）的 llm 段读取 PDFX_LLM_API_KEY /
        PDFX_LLM_PROVIDER / PDFX_LLM_BASE_URL / PDFX_LLM_MODEL。两者从未桥接，
        导致即便用户在 GUI 配置了密钥，PDF 抽取阶段的 LLM 也因
        provider 默认 disabled 且密钥为空而完全不生效。

        注：PDF 子系统的 llm.provider 仅接受 disabled / openai_compatible，
        因此这里把 GUI 的非 disabled 类型统一映射为 openai_compatible
        （兼容 OpenAI / Ollama / 自定义 OpenAI 风格端点）。
        """
        main = self.window()
        loader = getattr(main, "_load_ai_config_from_env", None)
        if loader is None:
            return
        try:
            ai_config = loader()
        except Exception:
            return
        provider = ai_config.get("providers", {}).get("default", {})
        if ai_config.get("mode") != "enabled" or not isinstance(provider, dict):
            return
        credential = str(provider.get("api" + "_key", "") or "")
        base_url = str(provider.get("base_url", "") or "")
        # C47：本地端点（Ollama 等）无需 API Key 也应桥接；云端缺 key 才跳过
        is_local = "127.0.0.1" in base_url or "localhost" in base_url
        if not credential and not is_local:
            return

        gui_provider = str(provider.get("type", "openai_compatible"))
        pdf_provider = "openai_compatible" if gui_provider != "disabled" else "disabled"

        # D5：记录注入键，任务结束后从进程环境清除（减少密钥残留窗口）
        self._injected_keys = []
        injected: dict[str, str] = {}
        if not os.environ.get("PDFX_LLM_PROVIDER"):
            injected["PDFX_LLM_PROVIDER"] = pdf_provider
        if not os.environ.get("PDFX_LLM_API_KEY"):
            injected["PDFX_LLM_API_KEY"] = provider["api_key"]
        if not os.environ.get("PDFX_LLM_BASE_URL"):
            injected["PDFX_LLM_BASE_URL"] = provider.get("base_url", "")
        if not os.environ.get("PDFX_LLM_MODEL"):
            injected["PDFX_LLM_MODEL"] = provider.get("model", "")
        if not os.environ.get("PDFX_LLM_TIMEOUT"):
            injected["PDFX_LLM_TIMEOUT"] = str(provider.get("timeout_seconds", 60))
        for key, value in injected.items():
            os.environ[key] = value
            self._injected_keys.append(key)


    def _clear_injected_env(self) -> None:
        """D5：任务结束后清除本工作台注入的 PDFX_LLM_* 环境变量（减少密钥残留窗口）。"""
        for key in getattr(self, "_injected_keys", []):
            os.environ.pop(key, None)
        self._injected_keys = []


    # ── 取消 ───────────────────────────────────────────────────

    # ── 打开结果 ──────────────────────────────────────────────


    # ── 重置 ───────────────────────────────────────────────────
