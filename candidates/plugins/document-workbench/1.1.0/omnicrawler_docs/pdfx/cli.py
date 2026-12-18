from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from .config import check_project_output, load_config, validate_runtime_config
from .database import Database
from .exporter import export_stage
from .extraction import extraction_stage
from .ingest import ingest
from .ocr import ocr_stage
from .parser import parse_stage
from .project import validate_project_template
from .review import apply_review
from .service import database_status, run_extraction, run_processing, stage_failure
from .template_merge import merge_project_template
from .templates import DEFAULT_PDF_TEMPLATE
from .text_export import export_text_stage


def emit(stage: str, value: Any) -> None:
    print(json.dumps({"stage": stage, "result": value}, ensure_ascii=False, indent=2))


def doctor(config) -> dict[str, Any]:
    checks: dict[str, Any] = {
        "python": sys.version.split()[0],
        "config": str(config.path),
        "input_dir": {"path": str(config.input_dir), "exists": config.input_dir.exists()},
        "database": str(config.database),
        "output_dir": str(config.output_dir),
        "dependencies": {},
        "warnings": validate_runtime_config(config),
    }
    # Phase 0：fitz(PyMuPDF) → pdfplumber/pypdf/reportlab 探测
    for module in ("pdfplumber", "yaml", "openpyxl"):
        checks["dependencies"][module] = importlib.util.find_spec(module) is not None
    backend = str(config.ocr.get("backend", "none")).lower()
    if config.ocr.get("component"):
        from .component_ocr import describe_native
        try:
            checks["ocr_runtime"] = describe_native(str(config.ocr["component"]), backend)
        except (OSError, RuntimeError, ValueError, PermissionError) as exc:
            checks["ocr_runtime"] = {"available": False, "reason": str(exc)}
        return checks

    if backend == "paddle":
        from .dependencies import paddle_cache_status
        checks["ocr_models"] = paddle_cache_status(config.ocr)
        modules = ("paddleocr", "paddle", "numpy", "PIL")
        for module in modules:
            checks["dependencies"][module] = importlib.util.find_spec(module) is not None
        missing_modules = [module for module in modules if not checks["dependencies"][module]]
        models = checks["ocr_models"]
        files_present = bool(models.get("models")) and not models.get("missing")
        checks["ocr_runtime"] = {
            "backend": backend, "available": bool(files_present and not missing_modules),
            "model_files_present": files_present, "missing_modules": missing_modules,
            "missing_models": models.get("missing", []), "recognition_verified": False,
            "reason": "模型文件或依赖未齐；不会自动下载" if not files_present or missing_modules
                      else "所选模型文件与依赖已找到；未运行识别",
        }
    if backend == "tesseract":
        checks["dependencies"]["pytesseract"] = importlib.util.find_spec("pytesseract") is not None
        import os
        command = str(config.ocr.get("command") or os.environ.get("TESSERACT_CMD") or "tesseract")
        checks["dependencies"]["tesseract_program"] = shutil.which(command) is not None
        required = [lang.strip() for lang in str(config.ocr.get("lang") or "eng").split("+") if lang.strip()]
        directory = os.environ.get("TESSDATA_PREFIX")
        missing: list[str] = []
        if directory:
            base = Path(directory)
            for lang in required:
                parts = lang.split("/")
                if any(not part or not all(c.isalnum() or c in "_-" for c in part) for part in parts):
                    missing.append(lang)
                    continue
                model = base / (lang + ".traineddata")
                try:
                    present = model.is_file() and model.stat().st_size > 0
                except OSError:
                    present = False
                if not present:
                    missing.append(lang)
        checks["ocr_runtime"] = {
            "backend": backend,
            "available": all(checks["dependencies"][key] for key in ("pytesseract", "tesseract_program")) and not missing,
            "language_files_checked": bool(directory), "missing_languages": missing,
            "recognition_verified": False,
        }
    return checks


def status(db: Database) -> dict[str, Any]:
    return database_status(db)


#: 父解析器（顶层）选项：argparse 要求它们位于子命令**之前**。
_PARENT_OPTIONS = ("--config",)


def _hoist_parent_options(argv: list[str]) -> list[str]:
    """把写在子命令**之后**的父级选项搬到它前面（只搬位置，不改选项定义）。

    为什么需要：`argparse` 的父解析器选项必须写在子命令之前，于是
    `pdfx doctor --config X` 会报 `unrecognized arguments: --config X`；
    而从 `omnicrawler pdf …` 转进来的命令行里，用户很自然会写在后面。

    为什么**不**在顶层 CLI 里做"选项提升"：那需要复制一份 pdfx 的选项知识，
    等于第二个真源。这里只有**一条**关于**一个**选项的搬迁规则，选项本身仍只由
    :func:`build_parser` 定义 —— 不构成第二真源，也不会随 pdfx 演进而漂移。
    """
    hoisted: list[str] = []
    rest: list[str] = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in _PARENT_OPTIONS and index + 1 < len(argv):
            hoisted += [token, argv[index + 1]]
            index += 2
            continue
        if any(token.startswith(name + "=") for name in _PARENT_OPTIONS):
            hoisted.append(token)
            index += 1
            continue
        rest.append(token)
        index += 1
    return hoisted + rest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdf-core",
        allow_abbrev=False,
        description="十万级PDF结构化数据抽取流水线",
    )
    parser.add_argument("--config", default=DEFAULT_PDF_TEMPLATE, help="PDF 项目配置或内置模板引用")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="检查配置和运行环境")
    sub.add_parser("validate", help="只读校验配置、字段和正则")
    merge_parser = sub.add_parser("merge-template", help="基于保存的模板基线合并新版配置，不覆盖本地编辑")
    merge_parser.add_argument("--template", required=True, help="新版模板 YAML")
    merge_parser.add_argument("--base", help="生成项目时保存的模板 YAML；默认从项目目录的模板基线读取")
    merge_parser.add_argument("--apply", action="store_true", help="校验后原子写入项目配置；默认仅预览")
    ingest_parser = sub.add_parser("ingest", help="扫描PDF、去重并建立文件清单")
    ingest_parser.add_argument("--limit", type=int)
    parse_parser = sub.add_parser("parse", help="解析PDF原生文字层")
    parse_parser.add_argument("--limit", type=int)
    parse_parser.add_argument("--workers", type=int)
    ocr_parser = sub.add_parser("ocr", help="只OCR缺少可用文字层的页面")
    ocr_parser.add_argument("--limit-pages", type=int)
    ocr_parser.add_argument("--page-number", type=int, action="append", help="只识别指定页码（可重复，每份PDF同一页码）")
    ocr_parser.add_argument("--ocr-workers", type=int, default=1,
                            help="OCR 并行 worker 数（默认 1，串行；增加可加速但占用更多内存）")
    extract_parser = sub.add_parser("extract", help="候选页召回、结构化抽取和校验")
    extract_parser.add_argument("--limit", type=int)
    extract_parser.add_argument("--workers", type=int)
    export_parser = sub.add_parser("export", allow_abbrev=False, help="导出Excel和CSV")
    export_parser.add_argument("--confirmed", action="store_true", help="只读列出当前已确认产物，不重新导出")
    export_text_parser = sub.add_parser(
        "export-text", help="导出通用TXT、逐页JSONL和来源清单"
    )
    export_text_parser.add_argument("--limit", type=int)
    status_parser = sub.add_parser("status", allow_abbrev=False, help="查看各阶段进度")
    status_parser.add_argument("--confirmed", action="store_true", help="只读查看项目的当前确认代")
    status_parser.add_argument(
        "--previous-generation", action="append", metavar="ID",
        help="配合 --confirmed，只读打开明确指定且经已确认记录绑定的直接上一代",
    )
    reset_parser = sub.add_parser("reset", help="重置某一阶段及其下游结果")
    reset_parser.add_argument("stage", choices=["parse", "ocr", "extract"])
    review_parser = sub.add_parser("apply-review", allow_abbrev=False, help="导入人工复核后的Excel或CSV")
    review_parser.add_argument("--file", required=True, help="复核后的extraction_results.xlsx或review_queue.csv")
    review_parser.add_argument("--confirmed", action="store_true", help="复核指定且仍为当前的确认代")
    review_parser.add_argument("--generation", help="由 status --confirmed 返回的确认代标识")
    run_parser = sub.add_parser("run", help="依次运行全部阶段")
    run_parser.add_argument("--limit", type=int, help="仅用于首次小规模试跑")
    run_parser.add_argument("--workers", type=int)
    run_parser.add_argument("--ocr-workers", type=int, default=1)
    run_parser.add_argument("--skip-ocr", action="store_true")
    process_parser = sub.add_parser(
        "process", help="独立运行PDF解析流程：扫描、解析、OCR、文本导出"
    )
    process_parser.add_argument("--limit", type=int)
    process_parser.add_argument("--workers", type=int)
    process_parser.add_argument("--ocr-workers", type=int, default=1)
    process_parser.add_argument("--skip-ocr", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(_hoist_parent_options(sys.argv[1:] if argv is None else argv))
    try:
        if args.command == "validate":
            result = validate_project_template(args.config)
            emit("validate", result)
            if not result["valid"]:
                raise SystemExit(2)
            return
        if args.command == "merge-template":
            from .templates import resolve_pdf_project_config
            template = resolve_pdf_project_config(args.template)
            base = args.base
            if base is None:
                import json
                sidecar = str(args.config) + ".template-base.json"
                saved = json.loads((resolve_pdf_project_config(sidecar)).read_text(encoding="utf-8"))
                if saved.get("version") != 1:
                    raise ValueError("PDF 模板基线格式无效")
                # The creator snapshots the exact original YAML; current local
                # edits are never treated as a common ancestor.
                base = saved.get("path")
                if not base:
                    raise ValueError("缺少 --base：请提供创建项目时保存的原始模板")
                from .template_merge import template_digest
                if template_digest(base) != saved.get("sha256"):
                    raise ValueError("模板基线内容已变化；请恢复原始基线或显式确认 --base")
            result = merge_project_template(args.config, base, template, apply=args.apply)
            emit("merge-template", result)
            if result["conflicts"]:
                raise SystemExit(2)
            return
        previous = getattr(args, "previous_generation", None)
        if previous is not None and (len(previous) != 1 or not args.confirmed):
            raise ValueError("--previous-generation 必须与 --confirmed 一起使用且只能指定一次")
        if getattr(args, "confirmed", False):
            from .confirmed_generation import (
                confirmed_previous_status, confirmed_status, review_confirmed,
            )

            if previous is not None:
                result = confirmed_previous_status(args.config, previous[0])
            elif args.command == "apply-review":
                if not args.generation:
                    raise ValueError("确认代复核必须明确传入 --generation")
                result = review_confirmed(args.config, args.file, args.generation)
            else:
                result = confirmed_status(args.config)
                if args.command == "export" and result["status"] != "confirmed":
                    raise ValueError("当前项目没有已确认的交付")
            emit(args.command, result)
            return
        if getattr(args, "generation", None):
            raise ValueError("--generation 只能和 --confirmed 配合使用")
        config = load_config(args.config)
        if args.command == "doctor":
            diagnostics = doctor(config)
            emit("doctor", diagnostics)
            if diagnostics.get("ocr_runtime", {}).get("available") is False:
                raise SystemExit(1)
            return
        if (config.ocr.get("component") and args.command in {"run", "process", "ocr"}
                and not getattr(args, "skip_ocr", False)):
            from .component_ocr import describe_native
            # Detect a wheel or a language pack before rendering any PDF or writing artifacts.
            describe_native(str(config.ocr["component"]), str(config.ocr.get("backend", "")))
        elif (str(config.ocr.get("backend", "")).lower() == "paddle"
              and args.command in {"run", "process", "ocr"} and not getattr(args, "skip_ocr", False)):
            from .ocr import _require_paddle_models
            _require_paddle_models(config.ocr)
        check_project_output(config)
        config.work_dir.mkdir(parents=True, exist_ok=True)
        config.output_dir.mkdir(parents=True, exist_ok=True)
        with Database(config.database) as db:
            if args.command == "ingest":
                emit("ingest", ingest(config, db, args.limit))
            elif args.command == "parse":
                emit("parse", parse_stage(config, db, args.limit, args.workers))
            elif args.command == "ocr":
                result = ocr_stage(config, db, args.limit_pages, ocr_workers=args.ocr_workers,
                                   page_numbers=args.page_number)
                emit("ocr", result)
                if result.get("failed") or result.get("auto_unavailable"):
                    raise SystemExit(1)
            elif args.command == "extract":
                result = extraction_stage(config, db, args.limit, args.workers)
                emit("extract", result)
                if stage_failure(result):
                    raise SystemExit(1)
            elif args.command == "export":
                emit("export", export_stage(config, db))
            elif args.command == "export-text":
                emit("export-text", export_text_stage(config, db, args.limit))
            elif args.command == "status":
                emit("status", status(db))
            elif args.command == "reset":
                db.reset_stage(args.stage)
                emit("reset", {"stage": args.stage, "ok": True})
            elif args.command == "apply-review":
                emit("apply-review", apply_review(config, db, args.file))
            elif args.command == "run":
                # S2.3.4：手写阶段链统一走 service（阶段隔离/短路/降级语义一致）
                result = run_extraction(
                    args.config,
                    limit=args.limit,
                    workers=args.workers,
                    run_ocr=not args.skip_ocr,
                    ocr_workers=args.ocr_workers,
                    callback=emit,
                )
                emit("run", result)
                if stage_failure(result):
                    raise SystemExit(1)
            elif args.command == "process":
                # S2.3.4：手写阶段链统一走 service（ingest/parse/ocr/text_export）
                result = run_processing(
                    args.config,
                    limit=args.limit,
                    workers=args.workers,
                    ocr_workers=args.ocr_workers,
                    run_ocr=not args.skip_ocr,
                    callback=emit,
                )
                emit("process", result)
                if stage_failure(result):
                    raise SystemExit(1)
    except KeyboardInterrupt:
        print("用户中断；已完成的阶段结果已保存在数据库中。", file=sys.stderr)
        raise SystemExit(130)
    except Exception as exc:  # noqa: BLE001 - CLI error boundary
        print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
