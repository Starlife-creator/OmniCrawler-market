from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

from .config import ProjectConfig
from .database import Database
from .utils import sha256_file, stable_json, utcnow

MANIFEST_NAMES = (
    "source_manifest.jsonl",
    "download_manifest.jsonl",
    "downloads_manifest.jsonl",
)


def load_source_manifest(input_dir: Path) -> dict[Path, list[dict]]:
    """Load optional crawler provenance without coupling to a specific crawler."""
    by_path: dict[Path, list[dict]] = {}
    for name in MANIFEST_NAMES:
        manifest_path = input_dir / name
        if not manifest_path.exists():
            continue
        with manifest_path.open("r", encoding="utf-8-sig") as stream:
            for line_no, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"来源清单 {manifest_path} 第 {line_no} 行不是有效 JSON"
                    ) from exc
                if not isinstance(item, dict):
                    continue
                raw_path = (
                    item.get("file_path")
                    or item.get("local_path")
                    or item.get("path")
                    or item.get("filename")
                    or ""
                )
                if raw_path:
                    candidate = Path(str(raw_path)).expanduser()
                    if not candidate.is_absolute():
                        candidate = input_dir / candidate
                    resolved = candidate.resolve()
                    # 安全防御：拒绝清单中指向 input_dir 外部的路径
                    allowed_root = input_dir.resolve()
                    if allowed_root not in resolved.parents and resolved != allowed_root:
                        continue
                    by_path.setdefault(resolved, []).append(item)
    return by_path


def _inspect(path: Path) -> tuple[int | None, bool, str | None, str | None]:
    try:
        from pypdf import PdfReader

        with path.open("rb") as source:
            document = PdfReader(source)
            if document.is_encrypted:
                return None, True, None, None
            pages = len(document.pages)
            if not pages:
                return 0, False, "PDF 没有物理页", None
            try:
                info = document.metadata or {}
                selected = {
                    key[1:]: str(info[key])[:2048]
                    for key in ("/Title", "/Author", "/Subject", "/CreationDate", "/ModDate")
                    if info.get(key)
                }
            except Exception:  # malformed optional metadata must not hide readable pages
                selected = {}
            return pages, False, None, stable_json(selected)
    except Exception as exc:
        return None, False, f"{type(exc).__name__}: {exc}", None


def inspect_pdf(path: Path) -> tuple[int | None, bool, str | None]:
    return _inspect(path)[:3]


def _checked_path(path: Path, root: Path, cache: Path) -> Path:
    # Only regular files beneath the selected root may enter the database.
    if (not path.is_absolute() or not path.is_relative_to(root)
            or path.suffix.casefold() != ".pdf" or path.is_relative_to(cache)):
        raise ValueError("PDF 不在本次输入目录内")
    for part in (path, *path.parents):
        if part == root:
            break
        if part.is_symlink() or part.is_junction():
            raise ValueError("PDF 路径不能经过符号链接或联接点")
    if path.resolve() != path or not path.is_file():
        raise ValueError("PDF 来源已移动或不可用")
    return path


def _sources(config: ProjectConfig, cache: Path, selected: list[dict] | None) -> Iterator[tuple[Path, dict]]:
    root = config.input_dir.resolve()
    if selected is not None:
        for item in selected:
            path = _checked_path(Path(item["file_path"]), root, cache)
            if not isinstance(item.get("sha256"), str) or len(item["sha256"]) != 64:
                raise ValueError("本轮附件缺少已验证的内容摘要")
            yield path, item
        return
    by_path = load_source_manifest(root)
    # A basename alone may describe a different document in a sibling folder.
    for directory, children, files in root.walk(on_error=_raise_walk_error):
        children[:] = sorted(name for name in children
                             if directory / name != cache and not (directory / name).is_junction())
        for name in sorted(files):
            if Path(name).suffix.lower() != ".pdf":
                continue
            path = _checked_path(directory / name, root, cache)
            for meta in by_path.get(path, [{}]):
                yield path, meta


def _raise_walk_error(error: OSError) -> None:
    raise error


def _snapshot(path: Path, cache: Path, expected: str | None, known: str | None) -> tuple[str, Path]:
    """Bind processing to the exact bytes read, including same-size replacements."""
    if known:
        saved = cache / (known + ".pdf")
        if saved.is_file() and not saved.is_symlink() and sha256_file(path) == known:
            if expected and expected != known:
                raise ValueError("文件内容与来源清单不符，请刷新附件清单")
            if sha256_file(saved) == known:
                return known, saved
    digest = hashlib.sha256()
    fd, name = tempfile.mkstemp(dir=cache, prefix=".ingest-")
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as target, path.open("rb") as source:
            stat = os.fstat(source.fileno())
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
                target.write(chunk)
            after = path.stat()
            if (not os.path.samestat(stat, after) or target.tell() != after.st_size
                    or stat.st_mtime_ns != after.st_mtime_ns):
                raise ValueError("摄取时文件已改变，请重试")
        key = digest.hexdigest()
        if expected and expected != key:
            raise ValueError("文件内容与来源清单不符，请刷新附件清单")
        saved = cache / (key + ".pdf")
        if saved.is_symlink() or saved.is_junction():
            raise ValueError("拒绝链接原件")
        if not saved.exists() or sha256_file(saved) != key:
            os.replace(temp, saved)
        return key, saved
    finally:
        temp.unlink(missing_ok=True)


class IngestCancelled(Exception):
    pass


def ingest(
    config: ProjectConfig, db: Database, limit: int | None = None, *,
    selected_sources: list[dict] | None = None, should_stop: Callable[[], bool] | None = None,
) -> dict[str, int]:
    if limit is not None and limit < 0:
        raise ValueError("limit 不能为负数")
    if not config.input_dir.is_dir():
        raise FileNotFoundError(f"PDF目录不存在: {config.input_dir}")
    cache = config.work_dir / "originals"
    if cache.is_symlink() or cache.is_junction():
        raise ValueError("原件目录不能是链接")
    cache.mkdir(parents=True, exist_ok=True)
    now = utcnow()
    summary = {"found": 0, "new": 0, "duplicate": 0, "invalid": 0, "encrypted": 0, "versions": 0}
    # One transaction publishes the selection. Interrupted scans leave the last
    # committed selection and previous review decisions intact. Only immutable
    # content-addressed blobs may have been added outside the transaction.
    try:
        with db.transaction() as conn:
            conn.execute("CREATE TEMP TABLE previous_sources AS SELECT * FROM source_bindings")
            conn.execute("UPDATE source_observations SET active=0 WHERE active=1")
            conn.execute("UPDATE document_sources SET active=0 WHERE active=1")
            conn.execute("UPDATE documents SET active=0 WHERE active=1")
            for index, (path, meta) in enumerate(_sources(config, cache, selected_sources)):
                if limit is not None and index >= limit:
                    break
                if should_stop and should_stop():
                    raise IngestCancelled
                old = db.fetchone("SELECT doc_id,active FROM document_sources WHERE source_path=?", (str(path),))
                known = old["doc_id"] if old else None
                if known and (len(known) != 64 or set(known) - set("0123456789abcdef")):
                    raise ValueError("来源记录中原件摘要不合法")
                digest, saved = _snapshot(path, cache, meta.get("sha256"), known)
                if old and old["active"] and digest != known:
                    raise ValueError("同一次摄取中，同一路径的内容已改变，请重新选择")
                source_url = str(meta.get("source_url") or meta.get("pdf_url") or meta.get("url") or "").strip() or None
                source_meta = stable_json(meta) if meta else None
                summary["found"] += 1
                row = db.fetchone("SELECT active,status,metadata_json,snapshot_path FROM documents WHERE doc_id=?", (digest,))
                if not row or not row["snapshot_path"]:
                    count, encrypted, error, metadata = _inspect(saved)
                    status = "invalid" if error else ("needs_password" if encrypted else "ingested")
                    if not row:
                        conn.execute("""
                            INSERT INTO documents(doc_id,sha256,primary_path,filename,size_bytes,page_count,
                                is_encrypted,status,error,created_at,updated_at,snapshot_path,metadata_json)
                            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """, (digest, digest, str(path), path.name, saved.stat().st_size, count, int(encrypted),
                              status, error, now, now, str(saved), metadata))
                    else:
                        conn.execute("UPDATE documents SET snapshot_path=?,metadata_json=? WHERE doc_id=?",
                                     (str(saved), metadata, digest))
                else:
                    status = row["status"]
                if row:
                    summary["duplicate"] += 1
                elif status == "ingested":
                    summary["new"] += 1
                if not row or not row["active"]:
                    summary["versions"] += 1
                    summary["invalid"] += int(status == "invalid")
                    summary["encrypted"] += int(status == "needs_password")
                    conn.execute("UPDATE documents SET active=1, primary_path=?, filename=?, snapshot_path=? WHERE doc_id=?",
                                 (str(path), path.name, str(saved), digest))
                conn.execute("""
                    INSERT INTO document_sources(doc_id,source_path,source_url,source_meta_json,created_at,active)
                    VALUES(?,?,?,?,?,1)
                    ON CONFLICT(source_path) DO UPDATE SET doc_id=excluded.doc_id,source_url=excluded.source_url,
                        source_meta_json=excluded.source_meta_json,created_at=excluded.created_at,active=1
                """, (digest, str(path), source_url, source_meta, now))
                conn.execute("""
                    INSERT INTO source_observations(doc_id,source_path,source_url,source_meta_json,observed_at,active)
                    VALUES(?,?,?,?,?,1)
                """, (digest, str(path), source_url, source_meta, now))
            if should_stop and should_stop():
                raise IngestCancelled
            # Rotate only affected review versions. A -> B -> A must not
            # resurrect an old sheet; an identical rescan must not invalidate it.
            conn.execute("""
                WITH removed AS (SELECT * FROM previous_sources EXCEPT SELECT * FROM source_bindings),
                     added AS (SELECT * FROM source_bindings EXCEPT SELECT * FROM previous_sources)
                UPDATE record_revisions SET revision=lower(hex(randomblob(16)))
                WHERE record_id IN (
                    SELECT record_id FROM records WHERE doc_id IN (
                        SELECT doc_id FROM removed UNION SELECT doc_id FROM added
                    )
                )
            """)
            conn.execute("DROP TABLE temp.previous_sources")
    except IngestCancelled:
        return {**summary, "stopped": True, "cancelled": True, "published": False}
    return summary
