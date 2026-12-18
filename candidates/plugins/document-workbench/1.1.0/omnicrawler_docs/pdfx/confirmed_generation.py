"""Opt-in local PDF confirmation. Stock processing never reads the generation pointer."""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import os
import re
import sqlite3
import stat
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import replace
from io import StringIO
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory, mkdtemp
from uuid import uuid4

from .config import (
    check_project_output,
    parse_confirmed_config,
    validate_runtime_config,
)
from .database import Database
from .exporter import BASE_HEADERS, export_stage, safe_cell
from .ingest import _checked_path
from .record_groups import GROUP_HEADERS
from .review import _ReviewInputRefused, apply_review
from .service import _run_extraction, stage_failure
from .text_export import export_text_stage
from .utils import atomic_output_path, sha256_file

_ID = re.compile(r"[0-9a-f]{32}\Z")
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_RUN = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
_MAX_FILES = 192
_MAX_SOURCES = 64
_MAX_BYTES = 64 * 1024 * 1024
_RECEIPT_MAX = 512 * 1024
_DATABASE = "snapshot.sqlite3"
_SUMMARY = "output/summary.json"
_LOGGER = logging.getLogger(__name__)
# Confirmed only: this wire map matches the host's independent readback.
_REQUIRED = {
    "results_csv": "output/results.csv",
    "review_csv": "output/review_queue.csv",
    "long_csv": "output/field_values_long.csv",
    "documents_csv": "output/documents.csv",
    "errors_csv": "output/errors.csv",
    "excel": "output/extraction_results.xlsx",
    "pages_jsonl": "output/pages.jsonl",
    "text_manifest": "output/text_manifest.csv",
    "sources_csv": "output/sources.csv",
    "summary": _SUMMARY,
}


class _Cancelled(Exception):
    pass


def _poll(stop):
    if stop is not None and stop():
        raise _Cancelled


def _plain(path, directory=False):
    status = path.lstat()
    right_kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (
        not right_kind(status.st_mode)
        or getattr(status, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or path.resolve() != path
    ):
        raise ValueError("工作台确认路径不符合约定")
    return status


def _under(base, name):
    leaf = PurePosixPath(name)
    if (
        not leaf.parts
        or leaf.is_absolute()
        or leaf.as_posix() != name
        or any(
            part in {".", ".."} or ":" in part or "\\" in part for part in leaf.parts
        )
    ):
        raise ValueError("代内路径无效")
    return base.joinpath(*leaf.parts)


def _receipt(path):
    size = _plain(path).st_size
    if size > _MAX_BYTES:
        raise ValueError("工作台确认产物超过限额")
    return {"size": size, "sha256": sha256_file(path)}


def _metadata(path):
    found = _plain(path)
    if found.st_size > _RECEIPT_MAX:
        raise ValueError("工作台确认回执过大")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        data = stream.read(_RECEIPT_MAX + 1)
        if (
            not os.path.samestat(found, opened)
            or len(data) != found.st_size
            or os.fstat(stream.fileno()).st_mtime_ns != found.st_mtime_ns
        ):
            raise ValueError("工作台确认回执在读取期间改变")
    return data


def _write(path, value):
    data = json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True
    ).encode("utf-8")
    if len(data) > _RECEIPT_MAX:
        raise ValueError("工作台确认回执过大")
    _plain(path.parent, directory=True)
    if path.exists() or path.is_symlink():
        _plain(path)
    with atomic_output_path(path) as staged, staged.open("wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    return hashlib.sha256(data).hexdigest()


@contextmanager
def _lock(root):
    """All opt-in writers share the stable project lease, never a per-generation DB lock."""
    root.mkdir(parents=True, exist_ok=True)
    _plain(root, directory=True)
    lock = root / "writer.lease"
    if lock.exists() or lock.is_symlink():
        _plain(lock)
    with closing(sqlite3.connect(lock, timeout=0.1)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            raise RuntimeError("此文档项目正在确认另一代，请稍后重试") from exc
        yield


def _pointer(root):
    _plain(root, directory=True)
    try:
        return _metadata(root / "current.json")
    except FileNotFoundError:
        return None


def _read_inventory(generation_root, files):
    """Walk only described regular files and their parents. Never follow a junction."""
    expected = {*files, "manifest.json"}
    directories = set()
    for name in expected:
        _under(generation_root, name)
        directories.update(
            part.as_posix()
            for part in PurePosixPath(name).parents
            if part != PurePosixPath(".")
        )
    observed = set()
    stack = [generation_root]
    while stack:
        for child in stack.pop().iterdir():
            name = child.relative_to(generation_root).as_posix()
            if name not in expected and name not in directories:
                raise ValueError("当前工作台确认件不完整（含未声明文件或目录）")
            folder = name in directories
            _plain(child, directory=folder)
            if folder:
                stack.append(child)
            else:
                observed.add(name)
    if observed != expected:
        raise ValueError("当前工作台确认件不完整（缺声明文件）")


def _read_generation(root, config, pointer, expected_summary=None):
    """Identical checks before publication and when reopening a finalized generation."""
    generation, project_id = pointer["generation"], pointer["project_id"]
    if (
        pointer["schema"] != 1
        or not _ID.fullmatch(generation)
        or not _ID.fullmatch(project_id)
    ):
        raise ValueError("当前工作台确认记录无效")
    generations = root / "generations"
    _plain(generations, directory=True)
    generation_root = generations / generation
    _plain(generation_root, directory=True)
    raw = _metadata(generation_root / "manifest.json")
    if hashlib.sha256(raw).hexdigest() != pointer["manifest_sha256"]:
        raise ValueError("当前工作台确认回执已改变")
    manifest = json.loads(raw)
    if (
        manifest["schema"] != 1
        or manifest["generation"] != generation
        or manifest["project_id"] != project_id
        or manifest["database"] != _DATABASE
        or manifest["summary"] != _SUMMARY
        or manifest["output"] != "output"
        or manifest["project_config_path"] != str(config.path)
    ):
        raise ValueError("当前工作台项目或代次无效")
    files, sources = manifest["files"], manifest["sources"]
    if (
        not 1 <= len(files) <= _MAX_FILES
        or not {_DATABASE, _SUMMARY} <= files.keys()
        or sum(r["size"] for r in files.values()) > _MAX_BYTES
        or not 1 <= len(sources) <= _MAX_SOURCES
        or any(files[r["snapshot"]]["sha256"] != r["sha256"] for r in sources)
    ):
        raise ValueError("当前工作台确认件不完整")
    _read_inventory(generation_root, files)
    if any(_receipt(_under(generation_root, name)) != r for name, r in files.items()):
        raise ValueError("当前工作台确认件不完整（文件回读不符）")
    summary = json.loads(_metadata(generation_root / _SUMMARY))
    if summary["project_id"] != project_id or (
        expected_summary is not None and summary != expected_summary
    ):
        raise ValueError("当前工作台确认件不完整（汇总与本代不符）")
    output = _verify_output(generation_root, summary, sources, known_receipts=files)
    allowed = {
        _DATABASE,
        *(p.relative_to(generation_root).as_posix() for p in output),
        *(r["snapshot"] for r in sources),
    }
    if allowed != files.keys():
        raise ValueError("当前工作台确认件不完整（清单超出本代交付与原件）")
    _require_native_pages(generation_root / _DATABASE, project_id, sources)
    return manifest, generation_root, summary


def _require_native_pages(snapshot: Path, project_id: str, sources: list[dict]) -> None:
    """Use the parser's persisted decision, not PDF suffixes, TXT headers or guessed thresholds."""
    expected = {item["sha256"] for item in sources}
    with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as con:
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA trusted_schema=OFF")
        identity = con.execute("SELECT project_id FROM project_identity WHERE singleton=1").fetchone()
        if identity != (project_id,):
            raise ValueError("本代工作库与已确认项目不符，未确认本批交付")
        # Existing page PK is (doc_id,page_no), so count and endpoints also detect gaps.
        documents = con.execute("""
            SELECT d.doc_id, d.sha256, d.status, d.page_count, COUNT(p.page_no),
                   MIN(p.page_no), MAX(p.page_no),
                   SUM(CASE WHEN p.parse_method='native'
                                  AND p.ocr_status='not_needed'
                                  AND typeof(p.needs_ocr)='integer' AND p.needs_ocr=0
                                  AND p.printable_chars>0
                                  AND length(trim(p.native_text, char(9)||char(10)||char(13)||' '))>0
                                  AND length(trim(p.final_text, char(9)||char(10)||char(13)||' '))>0
                            THEN 1 ELSE 0 END)
              FROM documents d
              LEFT JOIN pages p ON p.doc_id=d.doc_id
             WHERE d.active=1
             GROUP BY d.doc_id, d.sha256, d.status, d.page_count
        """).fetchall()
    if {row[0] for row in documents} != expected or any(
        doc_id != digest
        or status not in {"extracted", "extracted_no_data"}
        or type(physical) is not int
        or physical < 1
        or (count, first, last, native) != (physical, 1, physical, physical)
        for doc_id, digest, status, physical, count, first, last, native in documents
    ):
        raise ValueError("本批含缺页、需要 OCR 或未取得原生正文的页，未确认本批交付")


def _current(root, config):
    raw = _pointer(root)
    if raw is None:
        return None
    manifest, generation_root, summary = _read_generation(root, config, json.loads(raw))
    return manifest, generation_root, raw, summary


def confirmed_project_input(config_path) -> Path:
    """Validate eligibility and give the window the configured input directory without starting work."""
    config, _, _ = _project(config_path)
    return config.input_dir


def confirmed_status(config_path):
    """Only an explicit caller opens the verified project generation. Never migrate or write."""
    config, root, digest = _project(config_path)
    try:
        current = _current(root, config)
    except FileNotFoundError:
        if root.exists() or root.is_symlink():
            raise
        current = None
    if current is None:
        return {"status": "not_confirmed"}
    manifest, generation_root, _, summary = current
    return {
        "status": "confirmed",
        "generation": manifest["generation"],
        "config_matches": digest == manifest["config_sha256"],
        "output_dir": str(generation_root / "output"),
        "summary": summary,
    }


def confirmed_previous_status(config_path, generation):
    """Read one explicitly named, verified, immediate predecessor."""
    if not isinstance(generation, str) or not _ID.fullmatch(generation):
        raise ValueError("历史确认代必须是完整的 32 位小写十六进制代次")
    return _read_previous(config_path, generation)


def confirmed_previous_preview(config_path):
    """Read the verified direct predecessor for an explicit, path-free desktop preview."""
    return _read_previous(config_path, None, preview=True)


def _check_previous_results_header(header):
    # Verify the archive's own export schema, not possibly changed live YAML labels.
    invalid = "上代结果表的预览格式无法核验"
    if (
        header[:len(BASE_HEADERS)] != BASE_HEADERS
        or len(set(header)) != len(header)
        or any(safe_cell(name) != name for name in header)
    ):
        raise ValueError(invalid)
    field_columns = header[len(BASE_HEADERS):]
    if tuple(field_columns[-len(GROUP_HEADERS):]) == GROUP_HEADERS:
        field_columns = field_columns[:-len(GROUP_HEADERS)]
    suffixes = ("", "_原始值", "_单位", "_页码", "_原文证据", "_字段置信度")
    group_width = len(suffixes)
    if not field_columns or len(field_columns) % group_width:
        raise ValueError(invalid)
    for start in range(0, len(field_columns), group_width):
        label = field_columns[start]
        if not label or len(label) > 100 or field_columns[start:start + group_width] != [
            label + suffix for suffix in suffixes
        ]:
            raise ValueError(invalid)


def _previous_results_preview(generation_root, manifest, summary):
    counters = {key: summary[key] for key in ("records", "needs_review")}
    if any(type(value) is not int or value < 0 for value in counters.values()):
        raise ValueError("上代确认汇总无效")
    relative = _REQUIRED["results_csv"]
    receipt = manifest["files"][relative]
    if receipt["size"] > _RECEIPT_MAX:
        return {**counters, "csv_excerpt": None, "excerpt_truncated": False}
    data = _metadata(_under(generation_root, relative))
    if len(data) != receipt["size"] or hashlib.sha256(data).hexdigest() != receipt["sha256"]:
        raise ValueError("上代结果在预览读取期间改变")
    max_chars = 8000
    internal_path = BASE_HEADERS.index("原始路径")
    with StringIO(data.decode("utf-8-sig"), newline="") as incoming, StringIO(newline="") as shown:
        try:
            reader = csv.reader(incoming, strict=True)
            header = next(reader, [])
            _check_previous_results_header(header)
            width = len(header)
            writer = csv.writer(shown)
            writer.writerow(header[:internal_path] + header[internal_path + 1:])
            for row in reader:
                if len(row) != width:
                    raise ValueError("上代结果表的预览列数不符")
                if shown.tell() <= max_chars:
                    writer.writerow(row[:internal_path] + row[internal_path + 1:])
        except csv.Error as exc:
            raise ValueError("上代结果表的预览格式无法核验") from exc
        text = shown.getvalue()
    return {**counters, "csv_excerpt": text[:max_chars], "excerpt_truncated": len(text) > max_chars}


def _read_previous(config_path, requested, *, preview=False):
    config, root, digest = _project(config_path)
    if not root.exists() and not root.is_symlink():
        raise ValueError("当前项目没有可核验的上一确认代")
    current = _current(root, config)
    if current is None:
        raise ValueError("当前项目没有可核验的上一确认代")
    anchor, _, pointer_before, _ = current
    parent = anchor.get("previous_generation")
    parent_sha = anchor.get("previous_manifest_sha256")
    if parent_sha is None:
        raise ValueError("当前确认记录没有可信的上一代摘要，不能重新打开")
    if (
        not isinstance(parent, str)
        or not _ID.fullmatch(parent)
        or parent == anchor["generation"]
        or not isinstance(parent_sha, str)
        or not _SHA.fullmatch(parent_sha)
    ):
        raise ValueError("当前确认记录的上一代绑定无效")
    if requested is not None and requested != parent:
        raise ValueError("指定确认代不是当前确认代已绑定的直接上一代")
    manifest, generation_root, summary = _read_generation(
        root,
        config,
        {
            "schema": 1,
            "generation": parent,
            "project_id": anchor["project_id"],
            "manifest_sha256": parent_sha,
        },
    )
    if preview:
        summary = _previous_results_preview(generation_root, manifest, summary)
    if (
        hashlib.sha256(_metadata(config.path)).hexdigest() != digest
        or _pointer(root) != pointer_before
    ):
        raise ValueError("项目配置或当前确认记录在历史读取期间改变，未打开")
    return {
        "status": "historical",
        "read_only": True,
        "generation": parent,
        "manifest_sha256": parent_sha,
        "current_generation": anchor["generation"],
        "config_matches": digest == manifest["config_sha256"],
        "summary": summary,
    }


def load_confirmed_config(config_path):
    """Host facade and Qt/CLI readers share the identical eligibility gate."""
    return _project(config_path)[0]


def _project(config_path):
    name = str(config_path).strip()
    if (
        not name
        or name.casefold().startswith("builtin:")
        or "${" in name
        or "secret://" in name.casefold()
        or Path(name).suffix.lower() not in {".yml", ".yaml"}
    ):
        raise ValueError("确认模式需要明确指定独立项目 YAML")
    supplied = Path(name).expanduser()
    status = supplied.lstat()
    if (
        not stat.S_ISREG(status.st_mode)
        or getattr(status, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError("确认模式需要普通的独立项目 YAML 文件")
    # Do not run the legacy resolver: a missing historical filename must not
    # open a bundled template (even before strict config eligibility is checked).
    config_file = supplied.resolve(strict=True)
    if config_file.suffix.lower() not in {".yml", ".yaml"}:
        raise ValueError("确认模式需要独立项目 YAML")
    snapshot = _metadata(config_file)
    digest = hashlib.sha256(snapshot).hexdigest()
    config = parse_confirmed_config(config_file, snapshot)
    if hashlib.sha256(_metadata(config.path)).hexdigest() != digest:
        raise ValueError("项目配置在读取期间改变")
    check_project_output(config)
    validate_runtime_config(config)
    root = config.work_dir / "confirmed-v1"
    if root.is_relative_to(config.input_dir) or root.is_relative_to(config.output_dir):
        raise ValueError("确认目录必须与输入及旧版输出隔离")
    return config, root, digest


def _new_root(root):
    generations = root / "generations"
    generations.mkdir(exist_ok=True)
    _plain(generations, directory=True)
    stage = generations / uuid4().hex
    stage.mkdir()
    return stage


def _hold_unconfirmed(root, root_identity, stage, stage_identity, pointer_before):
    """Move only this operation's still-unpublished directory; never sweep or delete."""
    if stage.parent != root / "generations" or not _ID.fullmatch(stage.name):
        raise ValueError("工作台暂存归属不明")
    if not os.path.samestat(root_identity, _plain(root, directory=True)):
        raise ValueError("工作台确认目录已改变")
    _plain(stage.parent, directory=True)
    if not os.path.samestat(stage_identity, _plain(stage, directory=True)):
        raise ValueError("工作台暂存目录已改变")
    if _pointer(root) != pointer_before or (
        pointer_before is not None and json.loads(pointer_before)["generation"] == stage.name
    ):
        raise ValueError("工作台当前确认记录已改变")

    held = root / "held-unconfirmed"
    held.mkdir(mode=0o700, exist_ok=True)
    held_identity = _plain(held, directory=True)
    if held_identity.st_dev != stage_identity.st_dev:
        raise ValueError("工作台暂存不能跨卷移动")
    slot = Path(mkdtemp(prefix="generation-", dir=held))
    slot_identity = _plain(slot, directory=True)
    dest = slot / stage.name
    # The absent leaf is inside an exclusive, owner-only slot; there is no
    # cooperative contender. Do not claim protection against hostile local races.
    if (
        not os.path.samestat(root_identity, _plain(root, directory=True))
        or not os.path.samestat(held_identity, _plain(held, directory=True))
        or not os.path.samestat(slot_identity, _plain(slot, directory=True))
        or not os.path.samestat(stage_identity, _plain(stage, directory=True))
        or _pointer(root) != pointer_before
    ):
        raise ValueError("工作台暂存归属在移动前改变")
    try:
        dest.lstat()
    except FileNotFoundError:
        pass
    else:
        raise FileExistsError("工作台暂存保留位置已存在")
    stage.rename(dest)


@contextmanager
def _generation_stage(root):
    """Register only stages allocated during this call, while the writer lease is held."""
    root_identity = _plain(root, directory=True)
    owned = None

    def allocate(current):
        nonlocal owned
        if owned is not None:
            raise RuntimeError("单次工作台执行不能创建多个暂存代")
        stage = _new_root(root)
        owned = stage, _plain(stage, directory=True), current[2] if current else None
        return stage

    try:
        yield allocate
    except BaseException:
        if owned is not None:
            try:
                _hold_unconfirmed(root, root_identity, *owned)
            except Exception:  # A retention error must not obscure the primary result.
                _LOGGER.warning("工作台未确认暂存仍保留原位：不能安全核实暂存归属或移动")
        raise


def _copy_input(source, dest, digest, ceiling):
    expected = _plain(source)
    if expected.st_size > ceiling:
        raise ValueError("工作台原件超过限额")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as incoming, dest.open("xb") as owned:
        info = os.fstat(incoming.fileno())
        if not os.path.samestat(expected, info):
            raise ValueError("原件在选取后发生变化")
        hasher = hashlib.sha256()
        count = 0
        while chunk := incoming.read(1024 * 1024):
            count += len(chunk)
            if count > ceiling:
                raise ValueError("工作台原件超过限额")
            hasher.update(chunk)
            owned.write(chunk)
    if hasher.hexdigest() != digest:
        raise ValueError("原件与本次已验证来源摘要不符")
    return count


def _capture_inputs(config, stage, selection, stop):
    if not isinstance(selection, list) or not 1 <= len(selection) <= _MAX_SOURCES:
        raise ValueError("确认模式必须显式选择有限数量的已校验原件")
    local, manifest, seen_paths = [], [], {}
    budget = _MAX_BYTES
    for row in selection:
        _poll(stop)
        original = _checked_path(
            Path(row["file_path"]), config.input_dir, config.work_dir / "originals"
        )
        digest, source_url = row["sha256"], row.get("source_url")
        if (
            not isinstance(digest, str)
            or not _SHA.fullmatch(digest)
            or (
                source_url is not None
                and (not isinstance(source_url, str) or len(source_url) > 4096)
            )
        ):
            raise ValueError("本次已验证来源摘要或 URL 不合法")
        source_url = source_url.strip() or None if source_url else None
        if original in seen_paths:
            name, old_digest = seen_paths[original]
            if old_digest != digest:
                raise ValueError("同一附件有相互矛盾的原件摘要")
        else:
            name = f"inputs/{len(seen_paths)}/{original.name}"
            budget -= _copy_input(original, _under(stage, name), digest, budget)
            seen_paths[original] = name, digest
        manifest.append(
            {
                "file_path": str(original),
                "sha256": digest,
                "source_url": source_url,
                "snapshot": name,
            }
        )
        local.append(
            {
                "file_path": str(_under(stage, name)),
                "sha256": digest,
                "source_url": source_url,
            }
        )
    return local, manifest


def _backup(from_database, target):
    """Closed standalone bytes: readers never borrow or depend on a WAL."""
    with closing(
        sqlite3.connect(from_database.as_uri() + "?mode=ro", uri=True)
    ) as source:
        source.execute("PRAGMA query_only=ON")
        source.execute("PRAGMA trusted_schema=OFF")
        with closing(sqlite3.connect(target)) as dest:
            source.backup(dest)
            if dest.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                raise ValueError("工作台确认快照未脱离 WAL")
            if dest.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                raise ValueError("工作台数据库快照校验失败")


def _verify_output(stage, summary, sources, known_receipts=None):
    files = summary["files"]
    output = stage / "output"
    _plain(output, directory=True)
    _plain(output / "text", directory=True)

    def proof(path):
        if known_receipts is not None:
            return known_receipts[path.relative_to(stage).as_posix()]
        return _receipt(path)

    on_disk = json.loads(_metadata(stage / _SUMMARY))
    if (
        summary != on_disk
        or files != {role: str(_under(stage, rel)) for role, rel in _REQUIRED.items()}
        or set(summary["sha256"]) != set(files) - {"summary"}
    ):
        raise ValueError("确认模式需要完整的正文、表格和汇总")
    declared = set()
    for key, value in files.items():
        path = Path(value)
        if path.parent != output or path in declared:
            raise ValueError("工作台交付项必须属于本代")
        declared.add(path)
        entry = proof(path)
        if key != "summary" and entry["sha256"] != summary["sha256"][key]:
            raise ValueError("工作台交付文件摘要不符")
    counts = Counter(
        (str(_under(stage, r["snapshot"])), r["sha256"], r["source_url"] or "")
        for r in sources
    )
    with Path(files["sources_csv"]).open(encoding="utf-8-sig", newline="") as stream:
        observed = Counter(
            (r["原始路径"], r["文档ID"], r["来源URL"]) for r in csv.DictReader(stream)
        )
    if counts != observed:
        raise ValueError("交付来源与本代原件不符")
    with Path(files["text_manifest"]).open(encoding="utf-8-sig", newline="") as stream:
        text_seen = set()
        for row in csv.DictReader(stream):
            path = Path(row["TXT路径"])
            if (
                path.parent != output / "text"
                or path in declared
                or row["文档ID"] in text_seen
            ):
                raise ValueError("正文清单出现跨代或重复项目")
            if proof(path) != {
                "size": int(row["TXT字节数"]),
                "sha256": row["TXT_SHA256"],
            }:
                raise ValueError("独立正文回读校验失败")
            declared.add(path)
            text_seen.add(row["文档ID"])
    if text_seen != {r["sha256"] for r in sources}:
        raise ValueError("正文缺少本代原件")
    actual = {path for path in output.rglob("*") if path.is_file()}
    if actual != declared:
        raise ValueError("存在不在工作台交付清单内的产物")
    return declared


def _publish(config, root, stage, current, digest, sources, summary, host_run_id, stop):
    previous, _, pointer_before, _ = (
        current if current is not None else (None, None, None, None)
    )
    _poll(stop)
    if sha256_file(config.path) != digest:
        raise ValueError("项目配置在准备期间改变，不替换上一代")
    output = _verify_output(stage, summary, sources)
    snapshot = stage / _DATABASE
    for row in sources:
        if _receipt(_under(stage, row["snapshot"]))["sha256"] != row["sha256"]:
            raise ValueError("本代原件快照已改变，未确认")
    all_files = (
        output | {snapshot} | {_under(stage, row["snapshot"]) for row in sources}
    )
    if (
        len(all_files) > _MAX_FILES
        or sum(_plain(p).st_size for p in all_files) > _MAX_BYTES
    ):
        raise ValueError("确认代产物超过限额")
    for path in sorted(all_files):
        _plain(path)
        with path.open("rb+") as stream:
            os.fsync(stream.fileno())
    manifest = {
        "schema": 1,
        "generation": stage.name,
        "project_id": summary["project_id"],
        "config_sha256": digest,
        "project_config_path": str(config.path),
        "previous_generation": previous["generation"] if previous else None,
        # Use the old pointer already verified under the project writer lease.
        # Never derive a trusted parent pin by discovering directories on disk.
        "previous_manifest_sha256": (
            json.loads(pointer_before)["manifest_sha256"] if previous is not None else None
        ),
        "host_run_id": host_run_id,
        "database": _DATABASE,
        "output": "output",
        "summary": _SUMMARY,
        "files": {
            p.relative_to(stage).as_posix(): _receipt(p) for p in sorted(all_files)
        },
        "sources": sources,
    }
    sha = _write(stage / "manifest.json", manifest)
    next_pointer = {
        "schema": 1,
        "generation": stage.name,
        "project_id": summary["project_id"],
        "manifest_sha256": sha,
    }
    # This is the last call into caller-provided code. The project lease is
    # still held. Reopen exactly what a reader would get, compare the original
    # pointer bytes and config, and then immediately do the one atomic switch.
    _poll(stop)
    _read_generation(root, config, next_pointer, expected_summary=summary)
    if _pointer(root) != pointer_before:
        raise ValueError("当前确认记录在准备期间改变，不替换上一代")
    if hashlib.sha256(_metadata(config.path)).hexdigest() != digest:
        raise ValueError("项目配置在准备期间改变，不替换上一代")
    _write(root / "current.json", next_pointer)
    return stage.name


def _rebind_db(db, stage, sources, old_stage=None):
    """Keep this generation self-contained; never mutate another generation's DB."""
    paths = {r["sha256"]: str(_under(stage, r["snapshot"])) for r in sources}
    with db.transaction() as conn:
        if old_stage is not None:
            owned = {
                (
                    str(_under(old_stage, r["snapshot"])),
                    str(_under(stage, r["snapshot"])),
                )
                for r in sources
            }
            for before, after in sorted(owned):
                conn.execute(
                    "UPDATE documents SET primary_path=? WHERE primary_path=?",
                    (after, before),
                )
                conn.execute(
                    "UPDATE document_sources SET source_path=? WHERE source_path=?",
                    (after, before),
                )
                conn.execute(
                    "UPDATE source_observations SET source_path=? WHERE source_path=?",
                    (after, before),
                )
        for digest, path in paths.items():
            conn.execute(
                "UPDATE documents SET snapshot_path=? WHERE doc_id=?", (path, digest)
            )


def extract_confirmed(
    config_path,
    *,
    selected_sources=None,
    host_run_id=None,
    auto_prepare=True,
    run_ocr=False,
    callback=None,
    should_stop=None,
    workers=None,
):
    """Run the existing extraction stages on private state and confirm one complete set."""
    if (
        not auto_prepare
        or run_ocr
        or (
            host_run_id is not None
            and (not isinstance(host_run_id, str) or not _RUN.fullmatch(host_run_id))
        )
    ):
        raise ValueError("当前确认候选只支持完整的本地文本抽取")
    config, root, digest = _project(config_path)
    try:
        _poll(should_stop)
        with _lock(root), _generation_stage(root) as allocate:
            current = _current(root, config)
            previous = current[0] if current else None
            stage = allocate(current)
            local, sources = _capture_inputs(
                config, stage, selected_sources, should_stop
            )
            with TemporaryDirectory(dir=root, prefix="prepare-") as tmp:
                work = Path(tmp)
                working = replace(
                    config,
                    input_dir=stage / "inputs",
                    work_dir=work,
                    output_dir=stage / "output",
                    database=work / "working.sqlite3",
                )
                if previous is not None:
                    with Database(working.database) as db, db.transaction() as conn:
                        conn.execute(
                            "UPDATE project_identity SET project_id=? WHERE singleton=1",
                            (previous["project_id"],),
                        )
                def inherit_review(fresh):
                    if current is not None:
                        from .review_inheritance import carry_direct_review

                        carry_direct_review(
                            working, fresh, current[1] / _DATABASE, current, stage, sources, digest,
                            original_config_path=config.path, poll=lambda: _poll(should_stop),
                        )

                result = _run_extraction(
                    working,
                    selected_sources=local,
                    run_ocr=False,
                    workers=workers,
                    callback=callback,
                    should_stop=should_stop,
                    _carry_before_export=inherit_review,
                )
                if result.get("cancelled"):
                    raise _Cancelled
                _poll(should_stop)
                if error := stage_failure(result):
                    raise ValueError(error)
                with Database(working.database) as db:
                    _rebind_db(db, stage, sources)
                _backup(working.database, stage / _DATABASE)
            generation = _publish(
                config,
                root,
                stage,
                current,
                digest,
                sources,
                result["export"],
                host_run_id,
                should_stop,
            )
            return {**result, "confirmed_generation": generation}
    except _Cancelled:
        return {"stopped": True, "cancelled": True}


def review_confirmed(config_path, review_path, expected_generation):
    """Apply a decision only to the requested current generation, then confirm a private successor."""
    if not isinstance(expected_generation, str) or not _ID.fullmatch(
        expected_generation
    ):
        raise _ReviewInputRefused("人工复核需要明确的当前确认代")
    config, root, digest = _project(config_path)
    with _lock(root), _generation_stage(root) as allocate:
        current = _current(root, config)
        if current is None or current[0]["generation"] != expected_generation:
            raise _ReviewInputRefused("人工复核不属于当前确认代")
        previous, parent, _, _ = current
        if digest != previous["config_sha256"]:
            raise _ReviewInputRefused("项目配置改变，请重新抽取并导出复核表")
        with TemporaryDirectory(dir=root, prefix="review-") as tmp:
            work = Path(tmp)
            working = replace(
                config,
                input_dir=parent / "inputs",
                work_dir=work,
                output_dir=work / "output",
                database=work / "working.sqlite3",
            )
            _backup(parent / _DATABASE, working.database)
            with Database(working.database) as db:
                reviewed = apply_review(working, db, review_path)
                if not reviewed["accepted"] and not reviewed["rejected"]:
                    return {
                        "ok": True,
                        "result": reviewed,
                        "confirmed_generation": expected_generation,
                    }
                stage = allocate(current)
                copied = set()
                sources = previous["sources"]
                for row in sources:
                    name = row["snapshot"]
                    if name not in copied:
                        _copy_input(
                            _under(parent, name),
                            _under(stage, name),
                            row["sha256"],
                            _MAX_BYTES,
                        )
                        copied.add(name)
                _rebind_db(db, stage, sources, old_stage=parent)
                working = replace(
                    working, input_dir=stage / "inputs", output_dir=stage / "output"
                )
                text_export = export_text_stage(working, db)
                summary = export_stage(working, db, text_export=text_export)
            _backup(working.database, stage / _DATABASE)
        generation = _publish(
            config, root, stage, current, digest, sources, summary, None, None
        )
        return {
            "ok": True,
            "result": reviewed,
            "confirmed_generation": generation,
            "export": summary,
        }
