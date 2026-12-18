"""PDF Workbench —— 契约 1（`register`）插件入口，运行于 in_process。

为什么是契约 1 而不是契约 2
--------------------------
契约 2（`handle` + subprocess）**不适合文件工作台**，这不是取舍而是硬冲突：
宿主审计器 `gate_host_boundaries` 对 subprocess 插件的限制是

```
36 处 gate1_uncontrolled_file_io   直接读写文件
```

而 文档工作台的核心动作**就是**自由读写文件：打开用户选的 PDF、
把五张表写到项目输出目录、在项目旁建 SQLite 库。契约 2 给出的
`files.read`（静态白名单）、`artifact.stream`（不透明、无路径）、
`temp.open`（会话临时）**没有一条能覆盖这三件事**。

要么把整个项目目录塞进白名单（那权限声明就成了摆设），
要么把每次文件操作都做成 SDK 能力（IPC 传二进制、性能不可接受）。
两条路都让契约失去意义。

契约 1 的设计意图正是这类需求：**经单独审批的受信任代码**，运行在宿主进程内。
`gate_host_boundaries` 对 `execution_mode: in_process` 直接 `return []`
（见 `plugin_audit.py:745`）——这是**有意的豁免**，不是绕过。

代价（必须写清楚，不隐瞒）
--------------------------
* **没有子进程隔离**：本插件与宿主同进程，bug 或恶意代码能直接影响宿主；
* **不接受公共市场投稿**：`PLUGIN_CONTRACT.md` 明确「契约 1 仅供明确受信任的
  本地扩展；不接受公共市场投稿」；
* 需要**逐台机器审批**：`plugins.in_process_allowlist` 条目要带 `expires`，
  且插件必须位于 `plugins.trusted_local_dirs` 内（否则 fail-closed 降级 subprocess）。

换取的是：**功能与内置版完全一致**（同一套 `pdfx` 代码，不经 IPC）。

安全边界（仍然生效的部分）
--------------------------
即使 in_process，下面这些**依然照旧**，不受本插件形态影响：

* 组件 OCR 仍经 `ComponentOCRBackend`，验签/注册表锁仍由宿主执行；
* LLM 出网仍受隐私闸门约束（`allow_pdf_content` 未开启即拒发）；
* 插件加载前仍要**签名验签**（`plugin_trust.pub.pem`）与静态审计。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
import sys
import traceback
from types import MemberDescriptorType, ModuleType
from typing import Any

PLUGIN_METADATA = {
    "name": "document-workbench",
    "version": "1.1.0",
    "api_version": 1,
    "description": "十万级 PDF 结构化数据抽取工作台——摄取、解析、OCR、字段抽取、复核与五表导出",
    "plugin_types": ["processor", "exporter"],
    "category": "document-processing",
    "tags": ["pdf", "ocr", "extraction", "table", "workbench"],
    # Calling a signed native OCR component requires a per-package project grant.
    "permissions": ["component:ocr"],
    "domains": [],
    "input_files": [],
    # 依赖声明格式为 [{name, version, license}]（`plugin_audit.gate_dependencies_consistency`）。
    # `omnicrawler_docs` 是本插件自带的包（实测导入会触发"未声明"检查，必须列出）；
    # `yaml` 是 PDF 项目配置解析的硬依赖。
    "dependencies": [
        {"name": "omnicrawler_docs", "version": "1.0.0", "license": "Apache-2.0"},
        {"name": "yaml", "version": ">=6.0,<7.0", "license": "MIT"},
    ],
    "license": "Apache-2.0",
    "execution_mode": "in_process",
    "min_core_version": "1.3.2",
}


# v2 separates processing from extraction and keeps the caller's review transaction.
DOCUMENT_OPERATIONS_VERSION = 3
# A v3 host must verify this independent marker before confirmed preflight.
DOCUMENT_CONFIRMED_CONFIG_VERSION = 1


class DocumentWorkbenchProcessor:
    """`processor` 类型适配器：把 PDF 主流程暴露给管线。

    为什么用**工厂 + 实例**而不是直接注册函数：宿主 `Registry` 存的是
    `Factory`（可调用对象），每次任务取一个新实例，避免跨任务串状态。
    """

    name = "pdf_workbench"

    def process(self, payload: dict[str, Any]) -> dict[str, Any]:
        """执行 PDF 处理主流程。参数与返回值语义见 `README.md`。"""
        from omnicrawler_docs.pdfx.service import run_extraction, stage_failure

        # **完整管线**是 run_extraction(auto_prepare=True)，不是 run_processing。
        #
        # 实测踩到：run_processing 只做 ingest → parse → ocr → text_export，
        # 返回里**没有** extract 键；用它当 "processor.process" 会让抽取结果
        # 永远为空（五表照常产出，但字段全是空的）。真正串起
        # ingest→parse→ocr→extract→export 的是 run_extraction，
        # 它的 auto_prepare=True 会先补跑前置阶段。
        #
        # 两个函数都收**配置路径**（内部 prepare_config 再加载），不是对象。
        with _config_path(payload) as config_path:
            result = run_extraction(config_path)
            reason = stage_failure(result)
            if reason:
                return {"ok": False, "error": reason, "result": result}
            return {"ok": True, "result": result}


class DocumentWorkbenchExporter:
    """`exporter` 类型适配器：五表导出。"""

    name = "pdf_workbench_export"

    def export(self, payload: dict[str, Any]) -> dict[str, Any]:
        from omnicrawler_docs.pdfx.database import Database
        from omnicrawler_docs.pdfx.exporter import export_stage

        config = _resolve_project_config(payload)
        with Database(config.database) as db:
            summary = export_stage(config, db)
        return {"ok": True, "summary": summary, "artifact_path": summary.get("files")}


@contextmanager
def _config_path(payload: dict[str, Any]) -> Iterator[str]:
    """Borrow an explicit project path; own only the temporary file for inline YAML."""
    import tempfile

    import yaml

    path = payload.get("config_path") or payload.get("project")
    if path:
        yield str(path)
        return
    inline = payload.get("config")
    if not isinstance(inline, dict):
        raise ValueError("需要 config_path 或 config（内联项目配置）")
    # Reopenable on Windows as well. The context owns the exact file on both
    # success and exceptions; a caller's similarly named file is never removed.
    with tempfile.NamedTemporaryFile(
        "w", suffix=".yaml", encoding="utf-8", delete_on_close=False
    ) as temporary:
        yaml.safe_dump(inline, temporary, allow_unicode=True)
        temporary.close()
        yield temporary.name


def _resolve_project_config(payload: dict[str, Any]) -> Any:
    from omnicrawler_docs.pdfx.config import load_config

    with _config_path(payload) as path:
        return load_config(path)


def bind_document_ocr(access: Any) -> None:
    """The verified native host can supply ONLY its permission-checked OCR operations."""
    from omnicrawler_docs.pdfx.component_ocr import bind_host

    bind_host(access)


def selfcheck() -> dict[str, Any]:
    """插件自检：报告缺失的必需/可选依赖。

    这项存在的理由：插件装在用户机器上，缺 `openpyxl`/`pypdfium2` 之类
    可选依赖时，用户看到的应该是"缺少 X，请安装"，而不是一个 ImportError 栈。
    """
    import importlib

    required = [
        "omnicrawler_docs.pdfx.config",
        "omnicrawler_docs.pdfx.database",
        "omnicrawler_docs.pdfx.parser",
        "omnicrawler_docs.pdfx.service",
    ]
    # **必须与实测导入图一致**：此前只列了 6 项，而插件实际用 24 个第三方包，
    # 缺依赖时自检会误报"一切正常"（2026-11-23 实测：18 个包未被覆盖）。
    #
    # 分三档，判据是"缺了会导致什么"：
    optional = {
        # ① 核心链路：缺了主流程跑不动（但会给出明确原因）
        "yaml": "项目配置读写（必需）",
        "pypdfium2": "PDF 页面渲染",
        "pdfplumber": "PDF 文本层提取",
        "pypdf": "PDF 文本层（备用）",
        "pdfminer": "PDF 版面分析",
        "openpyxl": "Excel 五表导出",
        "reportlab": "PDF 写出",
        # ② 特定格式：只用该格式时才需要
        "pyarrow": "Parquet 读写",
        "duckdb": "DuckDB 读写",
        "docx": "DOCX 表格写出",
        "pptx": "PPTX 表格写出",
        "PIL": "图片读写（OCR 前处理）",
        "bs4": "HTML 解析",
        "chardet": "编码探测（缺失则回退 UTF-8）",
        "defusedxml": "XML 安全解析（Office 文档）",
        "regex": "高级正则（Unicode 属性）",
        # ③ OCR 引擎：二选一
        "paddleocr": "PaddleOCR 引擎",
        "paddle": "PaddleOCR 运行时",
        "pytesseract": "Tesseract 引擎",
        # ④ 宿主已提供 / GUI 才需要
        "numpy": "数值处理（OCR 与表格）",
        "psutil": "内存与进程信息",
        "PySide6": "GUI 界面（仅图形界面需要）",
        "cryptography": "凭据加密",
        "keyring": "系统钥匙串",
    }

    # 用 find_spec 而不是 import_module：既回答"装没装"，又不触发
    # 市场扫描器的「动态导入」硬拒规则（扫描器对 import_module 一律报 error）。
    missing_required: list[str] = []
    for name in required:
        try:
            if importlib.util.find_spec(name) is None:
                missing_required.append(name)
        except Exception as exc:  # noqa: BLE001 - 自检要报告而不是崩
            missing_required.append(f"{name}: {exc}")

    missing_optional: list[dict[str, str]] = []
    for name, purpose in optional.items():
        try:
            if importlib.util.find_spec(name) is None:
                missing_optional.append({"module": name, "purpose": purpose})
        except Exception:  # noqa: BLE001
            missing_optional.append({"module": name, "purpose": purpose})

    return {
        "ok": not missing_required,
        "required_missing": missing_required,
        "optional_missing": missing_optional,
        "version": PLUGIN_METADATA["version"],
    }


def register(registry: Any, context: Any = None) -> None:
    """契约 1 入口：把 文档工作台的能力注册进宿主。

    `registry` 是宿主 `Registry` 实例，提供 `register_processor` /
    `register_exporter` 等方法。`context` 可选（加载器支持两种签名）。

    注册的是**工厂**（lambda 返回新实例），不是实例本身：
    宿主按任务取实例，避免跨任务串状态。
    """
    registry.register_processor("pdf_workbench", lambda: DocumentWorkbenchProcessor())
    registry.register_exporter("pdf_workbench", lambda: DocumentWorkbenchExporter())


#: 供宿主/诊断调用「自检」的约定名（与 `PLUGIN_METADATA` 一起被静态读取）。
PDF_WORKBENCH_SELFCHECK = selfcheck


def _explicit_flag(values: dict[str, Any], key: str) -> bool:
    flag = values.get(key, False)
    if not isinstance(flag, bool):
        raise TypeError("确认模式开关必须为布尔值")
    return flag


def _literal_dict_item(value: object, key: str) -> object:
    if type(value) is not dict:
        return None
    return next((item for name, item in value.items() if type(name) is str and name == key), None)


def _known_host_requested_confirmation() -> bool:
    """Deny-only compatibility for a loaded host project; never load a config."""
    facade_name = "omnicrawler.services.document_facade"
    config_name = "omnicrawler.core.config"
    facade = _literal_dict_item(sys.modules, facade_name)
    config = _literal_dict_item(sys.modules, config_name)
    if type(facade) is not ModuleType or type(config) is not ModuleType:
        return False
    for module, expected in ((facade, facade_name), (config, config_name)):
        name = _literal_dict_item(vars(module), "__name__")
        if type(name) is not str or name != expected:
            return False
    context = _literal_dict_item(vars(facade), "_ACTIVE_PROJECT")
    cls = _literal_dict_item(vars(config), "AppConfig")
    if type(context) is not ContextVar or type(cls) is not type:
        return False
    context_name, class_name = context.name, cls.__name__
    if (
        type(context_name) is not str or context_name != "pdf_host_project"
        or type(class_name) is not str or class_name != "AppConfig"
    ):
        return False
    declared_module = raw_slot = None
    for name, value in vars(cls).items():
        if type(name) is str:
            if name == "__module__":
                declared_module = value
            elif name == "raw":
                raw_slot = value
    if type(declared_module) is not str or declared_module != config_name:
        return False
    active = context.get(None)
    if type(active) is not cls or type(raw_slot) is not MemberDescriptorType:
        return False
    slot_name = raw_slot.__name__
    if raw_slot.__objclass__ is not cls or type(slot_name) is not str or slot_name != "raw":
        return False
    try:
        raw = raw_slot.__get__(active, cls)
    except AttributeError:
        return False
    pdf = _literal_dict_item(_literal_dict_item(raw, "processors"), "pdf")
    return _literal_dict_item(pdf, "require_confirmed_generation") is True


def _lost_host_confirmation(operation: str, payload: dict[str, Any]) -> bool:
    if operation == "pdf.load_config":
        mode_present = _literal_dict_item(payload, "confirmed") is True
    elif operation == "pdf.extract":
        options = _literal_dict_item(payload, "kwargs")
        run_id = _literal_dict_item(options, "host_run_id")
        mode_present = (
            _literal_dict_item(options, "confirm_generation") is True
            and type(run_id) is str and bool(run_id)
            and _literal_dict_item(options, "selected_sources") is not None
        )
    elif operation == "pdf.create_project":
        # An explicit confirmed project must already exist; never create a
        # legacy project on behalf of a host which dropped the opt-in.
        mode_present = False
    else:
        return False
    return not mode_present and _known_host_requested_confirmation()


def run_operation(operation: str, payload: dict[str, Any]) -> dict[str, Any]:
    """非注册类的辅助操作入口（自检 / 校验 / 状态 / 复核）。

    **为什么还要这个**：`register` 只能注册管线组件（processor/exporter），
    而工作台还有"校验配置""查状态""应用复核"这类一次性操作，
    它们不属于管线阶段。宿主诊断或 GUI 可直接调用本函数。

    任何异常都不外抛——多数失败（配置错误、缺依赖、组件未装）是可恢复的，
    应该让用户看到原因继续操作，而不是让宿主当成崩溃。
    """
    review_error_types: dict[type[Exception], str] | None = None
    confirmed_review = False
    try:
        if _lost_host_confirmation(operation, payload):
            return {"ok": False, "error": {
                "code": "confirmed_host_upgrade_required",
                "message": "宿主未传递本项目的确认代要求；请升级到已支持确认代的宿主。未转入工作台普通流程。",
            }}
        if operation.startswith("pdf."):
            # Never reinterpret a misplaced opt-in as an ordinary request.
            nested = payload.get("kwargs")
            if (
                ("confirmed" in payload and operation != "pdf.load_config")
                or ("confirm_generation" in payload and operation != "pdf.apply_review")
                or (
                    isinstance(nested, dict)
                    and (
                        "confirmed" in nested
                        or ("confirm_generation" in nested and operation != "pdf.extract")
                    )
                )
            ):
                raise ValueError("确认开关与操作不匹配")
        if operation == "pdf.selfcheck":
            return selfcheck()

        if operation == "pdf.validate":
            from omnicrawler_docs.pdfx.config import validate_runtime_config

            config = _resolve_project_config(payload)
            problems = validate_runtime_config(config)
            return {"ok": not problems, "problems": problems}

        if operation == "pdf.status":
            from omnicrawler_docs.pdfx.database import Database
            from omnicrawler_docs.pdfx.service import database_status

            config = _resolve_project_config(payload)
            with Database(config.database) as db:
                return {"ok": True, "status": database_status(db)}

        if operation == "pdf.apply_review":
            from omnicrawler_docs.pdfx.database import Database
            from omnicrawler_docs.pdfx.review import (
                _ReviewFileMissing,
                _ReviewInputRefused,
                apply_review,
            )

            review_error_types = {
                _ReviewInputRefused: "ValueError",
                _ReviewFileMissing: "FileNotFoundError",
            }
            if _explicit_flag(payload, "confirm_generation"):
                from omnicrawler_docs.pdfx.confirmed_generation import review_confirmed

                confirmed_review = True
                return review_confirmed(
                    payload["config_path"], payload["review_path"], payload["expected_generation"],
                )
            if "args" in payload or "kwargs" in payload:
                return apply_review(*payload.get("args", ()), **payload.get("kwargs", {}))
            config = _resolve_project_config(payload)
            review = payload.get("review_path") or payload.get("review")
            if not isinstance(review, (str, Path)) or not str(review).strip():
                raise ValueError("请提供已填写的 CSV 或 XLSX 复核文件路径")
            with Database(config.database) as db:
                result = apply_review(config, db, review)
            return {"ok": True, "result": result}

        if operation == "pdf.process":
            from omnicrawler_docs.pdfx.service import run_processing

            if "args" in payload or "kwargs" in payload:
                return run_processing(*payload.get("args", ()), **payload.get("kwargs", {}))
            with _config_path(payload) as path:
                return run_processing(path)

        if operation == "processor.process":
            return DocumentWorkbenchProcessor().process(payload)

        if operation == "exporter.export":
            return DocumentWorkbenchExporter().export(payload)

        # ── 宿主 facade 兼容操作（2026-11-17）──────────────────────────
        # 宿主侧 `services/document_facade.py` 保留了一组同名入口
        # （load_pdf_config / create_project_config / run_pdf_extraction …），
        # 这些是既有挂点（workbench / pdf_integration / preflight / cli）用的。
        # 插件必须能应答，否则宿主一调就失败。

        if operation == "pdf.load_config":
            if _explicit_flag(payload, "confirmed"):
                from omnicrawler_docs.pdfx.confirmed_generation import (
                    load_confirmed_config,
                )

                return load_confirmed_config(payload["config_path"])
            from omnicrawler_docs.pdfx.config import load_config

            return load_config(payload["config_path"])

        if operation == "pdf.create_project":
            from omnicrawler_docs.pdfx.project import create_project_config

            return create_project_config(*payload.get("args", []), **payload.get("kwargs", {}))

        if operation == "pdf.extract":
            from omnicrawler_docs.pdfx.service import run_extraction

            options = dict(payload.get("kwargs", {}))
            confirmed = _explicit_flag(options, "confirm_generation")
            options.pop("confirm_generation", None)
            if confirmed:
                from omnicrawler_docs.pdfx.confirmed_generation import extract_confirmed

                return extract_confirmed(*payload.get("args", []), **options)
            return run_extraction(*payload.get("args", []), **options)

        if operation == "pdf.database_status":
            from omnicrawler_docs.pdfx.service import database_status

            return database_status(payload["database"])

        if operation == "pdf.cli":
            from omnicrawler_docs.pdfx.cli import main as pdf_cli_main

            pdf_cli_main(list(payload.get("argv") or []))
            return {"ok": True}

        if operation == "pdf.processor":
            from omnicrawler_docs.apps import pdf_processor

            return pdf_processor.main(list(payload.get("argv") or []))

        if operation == "pdf.field_extractor":
            from omnicrawler_docs.apps import field_extractor

            return field_extractor.main(list(payload.get("argv") or []))

        if operation == "convertx.convert":
            from omnicrawler_docs.convertx import convert as convertx_convert

            return convertx_convert(*payload.get("args", []), **payload.get("kwargs", {}))

        if operation == "convertx.preset":
            from omnicrawler_docs.convertx.presets import get_preset

            return get_preset(payload["name"], payload.get("path"))

        if operation == "review.compare":
            # review 属**宿主侧**能力（运行对比用于记录删除/变更审计，被
            # services/record_deletions.py 使用），未随 文档工作台迁出。
            from omnicrawler.review.run_compare import compare_runs

            return compare_runs(*payload.get("args", []), **payload.get("kwargs", {}))

        return {
            "ok": False,
            "error": {"code": "unsupported_operation", "message": operation},
        }
    except Exception as exc:  # noqa: BLE001 - 插件边界：不把栈丢给宿主
        # Expected, explicitly typed review refusals return their existing
        # public diagnostic without formatting an internal stack. Unexpected
        # failures and all other operations retain the original diagnosis.
        error_type = (review_error_types or {}).get(type(exc))
        if not confirmed_review or error_type is None:
            traceback.print_exc()
        if error_type is None:
            error_type = type(exc).__name__
        return {
            "ok": False,
            "error": {
                "code": "plugin_failure",
                "message": f"{error_type}: {exc}",
            },
        }


# ── 模块级辅助（供宿主 facade 直接调用）──────────────────────────────────


def open_pdf_database(path: str | Path) -> Any:
    """打开 PDF 项目数据库，返回 Database 实例（调用方负责关闭）。"""
    from omnicrawler_docs.pdfx.database import Database

    return Database(Path(path))


def component_ocr_backend_class() -> Any:
    """返回组件式 OCR 后端类。

    宿主 `plugins.plugin_broker_host` 的 `component.ocr.recognize` 能力用它：
    插件请求宿主代调 OCR 组件时，宿主需要拿到这个类。
    """
    from omnicrawler_docs.pdfx.component_ocr import ComponentOCRBackend

    return ComponentOCRBackend


def pdf_views() -> Any:
    """返回 文档工作台的 GUI 视图模块（供宿主 `central_area` 按需加载）。

    返回的是**模块**而不是类：`DocumentWorkbenchView` 与 `ConvertView` 都在其中，
    它们的内部依赖（result / scan / worker）也都在插件内，宿主无需知道。
    """
    from omnicrawler_docs.gui_views import document_workbench_views

    return document_workbench_views


def convertx_module() -> Any:
    """返回一个**具备转换 API 的对象**（供宿主 omnicrawler convert 使用）。

    宿主 _handlers.py 需要 module.OutputRule 来构造输出规则。
    直接返回本插件模块是错的——它没有 OutputRule（实测
    AttributeError: 'module' object has no attribute 'OutputRule'）。

    所以这里包一层，把宿主实际用到的符号显式暴露出来。
    新增需要时在此追加，**不要**把插件模块本身丢给宿主——
    那等于让宿主耦合插件的内部布局。
    """
    from omnicrawler_docs.convertx import convert as _convert
    from omnicrawler_docs.convertx.output_rules import OutputRule as _OutputRule

    class _ConvertX:
        OutputRule = _OutputRule

        @staticmethod
        def convert(*args: Any, **kwargs: Any) -> Any:
            return _convert(*args, **kwargs)

    return _ConvertX


def table_io() -> Any:
    """返回表格数据读写注册表（供宿主 `transform` 命令使用）。

    **2026-11-22 起改为返回宿主实现**（`omnicrawler.services.table_io`）。

    表格读写（csv/jsonl/xlsx/parquet/duckdb）已从本插件的 `convertx`
    **上提到宿主**——它是支柱①数据加工的通用能力，不该让 transform
    依赖 PDF 插件。

    插件侧保留本入口只为**兼容旧调用点**；实际返回的是同一份实现，
    不存在两份漂移。
    """
    from omnicrawler.services import table_io as host_table_io

    return host_table_io


def pdf_region_selector() -> Any:
    """返回 PDF 区域选择对话框类（供宿主 gui/main.py 按需加载）。"""
    from omnicrawler_docs.gui_views.pdf_region_selector import DocumentRegionSelectorDialog

    return DocumentRegionSelectorDialog


def parse_document(*args: Any, **kwargs: Any) -> Any:
    """解析文档为 IR（宿主 archive_analysis / doc_extractors 经 facade 调用）。"""
    from omnicrawler_docs.document_ir import parse_document as _parse

    return _parse(*args, **kwargs)


def document_block_class() -> Any:
    """返回 `DocumentBlock` 类。"""
    from omnicrawler_docs.document_ir.base import DocumentBlock

    return DocumentBlock
