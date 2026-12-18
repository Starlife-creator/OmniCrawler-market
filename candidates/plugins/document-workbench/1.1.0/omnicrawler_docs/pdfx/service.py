"""供独立模块和统一工作台调用的稳定服务 API。"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from contextlib import closing
from functools import wraps
from pathlib import Path
from typing import Any

from .config import (
    ProjectConfig,
    check_project_output,
    load_config,
    validate_runtime_config,
)
from .database import Database
from .exporter import export_stage
from .extraction import extraction_stage
from .ingest import ingest
from .ocr import ocr_stage
from .parser import parse_stage
from .refresh import refresh_processing
from .text_export import export_text_stage

LOGGER = logging.getLogger(__name__)

EventCallback = Callable[[str, dict[str, Any]], None]
StopCallback = Callable[[], bool]


def database_status(db: Database) -> dict[str, Any]:
    documents = {
        row["status"]: row["n"]
        for row in db.fetchall("SELECT status, COUNT(*) AS n FROM active_documents GROUP BY status")
    }
    pages = db.fetchone(
        """SELECT COUNT(*) AS total,
                  COALESCE(SUM(needs_ocr),0) AS need_ocr,
                  COALESCE(SUM(CASE WHEN ocr_status='done' THEN 1 ELSE 0 END),0) AS ocr_done,
                  COALESCE(SUM(is_candidate),0) AS candidates
           FROM active_pages"""
    )
    records = db.fetchone(
        """SELECT COUNT(*) AS total,
                  COALESCE(SUM(CASE WHEN review_status='needs_review' THEN 1 ELSE 0 END),0) AS needs_review,
                  COALESCE(SUM(CASE WHEN validation_status='invalid' THEN 1 ELSE 0 END),0) AS invalid
           FROM active_records"""
    )
    error_row = db.fetchone("SELECT COUNT(*) AS n FROM active_errors")
    errors = int(error_row["n"] if error_row else 0)
    return {
        "documents": documents,
        "pages": dict(pages) if pages else {},
        "records": dict(records) if records else {},
        "errors": errors,
    }


def _emit(callback: EventCallback | None, stage: str, result: dict[str, Any]) -> None:
    if callback:
        callback(stage, result)


def _stopped(should_stop: StopCallback | None) -> bool:
    return bool(should_stop and should_stop())


def prepare_config(config_path: str | Path) -> ProjectConfig:
    config = load_config(config_path)
    validate_runtime_config(config)
    check_project_output(config)
    config.work_dir.mkdir(parents=True, exist_ok=True)
    config.output_dir.mkdir(parents=True, exist_ok=True)
    return config


def _exclusive(operation):
    """Hold a process-safe, crash-released writer lease across the selected batch."""
    @wraps(operation)
    def run(config_path: str | Path, **options):
        if _stopped(options.get("should_stop")):
            return {"stopped": True, "cancelled": True}
        config = prepare_config(config_path)
        lock = config.database.with_suffix(config.database.suffix + ".lease")
        lock.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(lock, timeout=0.1)) as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                raise RuntimeError("此文档项目正在处理，请稍后重试") from exc
            return operation(config, **options)
    return run


def stage_failure(summary: dict[str, Any]) -> str | None:
    """Consistent terminal status for CLI, native processor and embedding hosts."""
    for stage in ("processing", "ingest", "parse", "ocr", "text_export", "extract", "export"):
        value = summary.get(stage)
        if isinstance(value, dict) and (
            value.get("failed") or value.get("stopped") or value.get("auto_unavailable")
            or value.get("ok") is False
        ):
            return str(value.get("error") or f"{stage}: 部分工作未完成")
        if stage == "processing" and isinstance(value, dict):
            nested = stage_failure(value)
            if nested:
                return nested
    if summary.get("stopped") or summary.get("failed") or summary.get("auto_unavailable") or summary.get("ok") is False:
        return str(summary.get("error") or "任务未完成")
    return None


def _run_processing(
    config: ProjectConfig,
    *,
    limit: int | None = None,
    selected_sources: list[dict] | None = None,
    workers: int | None = None,
    ocr_workers: int | None = None,
    ocr_pages: list[int] | None = None,
    run_ocr: bool = True,
    defer_text_export: bool = False,
    callback: EventCallback | None = None,
    should_stop: StopCallback | None = None,
) -> dict[str, Any]:
    """Ingest any local PDFs, parse pages, optionally OCR, and export text."""
    warnings = validate_runtime_config(config)
    _emit(callback, "warnings", {"items": warnings})
    results: dict[str, Any] = {"warnings": warnings}
    with Database(config.database) as db:
        for stage, operation in (
            ("ingest", lambda: ingest(config, db, limit, selected_sources=selected_sources, should_stop=should_stop)),
            (
                "parse",
                lambda: parse_stage(
                    config, db, limit, workers, should_stop=should_stop,
                ),
            ),
        ):
            if _stopped(should_stop):
                results.update(stopped=True, cancelled=True)
                return results
            _emit(callback, f"{stage}_started", {})
            if stage == "parse":
                # The backend version participates in the identity. Resolve it before
                # comparing stored results, rather than after the OCR queue is selected.
                from .ocr import preflight_backend
                try:
                    if run_ocr:
                        preflight_backend(config)
                except Exception as exc:  # noqa: BLE001 - OCR's existing failure path reports this
                    LOGGER.debug("OCR 依赖身份预检失败，交由 OCR 阶段处理: %s", exc)
                refreshed = refresh_processing(config, db)
                results["dependency_refresh"] = refreshed
                _emit(callback, "dependency_refresh", refreshed)
                if refreshed["dependency_notice"]:
                    _emit(callback, "warnings", {"items": [refreshed["dependency_notice"]]})
            # B1：阶段级异常隔离——单阶段失败保留已完成结果与失败清单，不整批 failed
            try:
                result = operation()
            except Exception as exc:  # noqa: BLE001 - stage isolation keeps partial results
                LOGGER.exception("PDF 管线阶段 %s 失败", stage)
                results[stage] = {"failed": True, "error": str(exc)}
                _emit(callback, stage, {"failed": True, "error": str(exc)})
                results["stopped"] = True
                return results
            results[stage] = result
            _emit(callback, stage, result)
            if result.get("stopped") or result.get("ok") is False:
                results["stopped"] = True
                results["cancelled"] = bool(result.get("cancelled") or _stopped(should_stop))
                return results
            if stage == "ingest" and not result.get("found"):
                results.update(stopped=True, failed=True, error="本次未选择可处理的 PDF，未覆盖旧导出")
                return results
        if run_ocr and not _stopped(should_stop):
            _emit(callback, "ocr_started", {})
            # D39：透传 ocr_workers，GUI/CLI 并行 OCR 才真正生效
            try:
                result = ocr_stage(
                    config,
                    db,
                    ocr_workers=ocr_workers or 1,
                    should_stop=should_stop,
                    page_numbers=ocr_pages,
                )
            except Exception as exc:  # noqa: BLE001 - stage isolation keeps partial results
                LOGGER.exception("PDF 管线阶段 ocr 失败")
                results["ocr"] = {"failed": True, "error": str(exc)}
                _emit(callback, "ocr", {"failed": True, "error": str(exc)})
                results["stopped"] = True
                return results
            results["ocr"] = result
            _emit(callback, "ocr", result)
            blocked = bool(result.get("stopped")) or result.get("ok") is False
            if not blocked and result.get("failed"):
                from .record_groups import page_plans

                blocked = bool(config.ocr.get("component")) or page_plans(config) is not None
            if blocked:
                results["stopped"] = True
                if result.get("cancelled") or _stopped(should_stop):
                    results["cancelled"] = True
                return results
        if _stopped(should_stop):
            results.update(stopped=True, cancelled=True)
            return results
        if defer_text_export:
            results["status"] = database_status(db)
            return results
        _emit(callback, "text_export_started", {})
        try:
            result = export_text_stage(config, db, limit)
        except Exception as exc:  # noqa: BLE001 - export failure keeps earlier stage results
            LOGGER.exception("PDF 管线阶段 text_export 失败")
            results["text_export"] = {"failed": True, "error": str(exc)}
            _emit(callback, "text_export", {"failed": True, "error": str(exc)})
            results["stopped"] = True
            return results
        results["text_export"] = result
        _emit(callback, "text_export", result)
        results["status"] = database_status(db)
        _emit(callback, "status", results["status"])
    return results


run_processing = _exclusive(_run_processing)


def _run_extraction(
    config: ProjectConfig,
    *,
    limit: int | None = None,
    selected_sources: list[dict] | None = None,
    workers: int | None = None,
    auto_prepare: bool = True,
    run_ocr: bool = True,
    ocr_workers: int | None = None,
    ocr_pages: list[int] | None = None,
    callback: EventCallback | None = None,
    should_stop: StopCallback | None = None,
    on_document: Callable[[int, int], None] | None = None,
    _carry_before_export: Callable[[Database], None] | None = None,
) -> dict[str, Any]:
    """Run extraction independently; missing ingest/parse stages can be prepared automatically."""
    if _carry_before_export is not None and not config.confirmed_rules_only:
        raise ValueError("复核承接仅可在确认模式下运行")
    results: dict[str, Any] = {}
    from .record_groups import page_plans, require_complete_export
    if selected_sources is not None and not auto_prepare:
        raise ValueError("指定本批来源时必须执行摄取，不能沿用上一次的工作台记录")
    grouped = page_plans(config) is not None
    if auto_prepare:
        results["processing"] = _run_processing(
            config,
            limit=limit,
            selected_sources=selected_sources,
            workers=workers,
            run_ocr=run_ocr,
            defer_text_export=True,
            ocr_workers=ocr_workers,
            ocr_pages=ocr_pages,
            callback=callback,
            should_stop=should_stop,
        )
        if results["processing"].get("stopped") or (grouped and stage_failure(results["processing"])):
            results["stopped"] = True
            results["cancelled"] = bool(results["processing"].get("cancelled"))
            return results
    if _stopped(should_stop):
        results.update(stopped=True, cancelled=True)
        return results
    if not auto_prepare:
        warnings = validate_runtime_config(config)
        results["warnings"] = warnings
        _emit(callback, "warnings", {"items": warnings})
    with Database(config.database) as db:
        if not db.fetchone("SELECT 1 FROM active_pages LIMIT 1"):
            return {**results, "failed": True, "error": "未找到本批已解析页面，请先处理 PDF"}
        _emit(callback, "extract_started", {})
        # B1：抽取/导出阶段异常隔离
        try:
            result = extraction_stage(
                config, db, limit, workers, should_stop=should_stop, on_document=on_document
            )
        except Exception as exc:  # noqa: BLE001 - stage isolation keeps partial results
            LOGGER.exception("PDF 抽取阶段失败")
            results["extract"] = {"failed": True, "error": str(exc)}
            _emit(callback, "extract", {"failed": True, "error": str(exc)})
            results["stopped"] = True
            return results
        results["extract"] = result
        _emit(callback, "extract", result)
        if result.get("ok") is False or (result.get("failed") and grouped):
            results["stopped"] = True
            results["export"] = {"published": False, "reason": "抽取失败，本次未覆盖旧导出"}
            return results
        if result.get("dependency_notice"):
            _emit(callback, "warnings", {"items": [result["dependency_notice"]]})
        if _stopped(should_stop):
            results.update(stopped=True, cancelled=True)
            return results
        if _carry_before_export is not None:
            _carry_before_export(db)
        _emit(callback, "export_started", {})
        if _stopped(should_stop):
            results.update(stopped=True, cancelled=True)
            return results
        try:
            if auto_prepare:
                require_complete_export(config, db)
                _emit(callback, "text_export_started", {})
                results["processing"]["text_export"] = export_text_stage(config, db, limit)
                _emit(callback, "text_export", results["processing"]["text_export"])
                if results["processing"]["text_export"].get("ok") is False:
                    results["stopped"] = True
                    return results
                if _stopped(should_stop):
                    results.update(stopped=True, cancelled=True)
                    return results
            result = export_stage(config, db, text_export=results.get("processing", {}).get("text_export"))
        except Exception as exc:  # noqa: BLE001 - export failure keeps extraction results
            LOGGER.exception("PDF 导出阶段失败")
            results["export"] = {"failed": True, "error": str(exc)}
            _emit(callback, "export", {"failed": True, "error": str(exc)})
            results["stopped"] = True
            return results
        results["export"] = result
        _emit(callback, "export", result)
        results["status"] = database_status(db)
        _emit(callback, "status", results["status"])
    return results


run_extraction = _exclusive(_run_extraction)
