from __future__ import annotations

import csv
import hashlib
import re
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

from .config import ProjectConfig
from .database import Database
from .dependencies import extraction_digest
from .exporter import (
    REVIEW_HEADERS,
    _wide_query,
    review_values,
    safe_cell,
    wide_headers,
)
from .ingest import _checked_path
from .normalization import EntityResolver
from .utils import sha256_file, stable_json, utcnow

ACCEPT = {"确认", "已确认", "通过", "接受", "accept", "accepted", "yes", "1"}
REJECT = {"排除", "拒绝", "删除", "reject", "rejected", "delete", "no", "0"}


CLEAR = "[清空]"


class _ReviewInputRefused(ValueError):
    """An explicitly recognized invalid or stale human review input."""


class _ReviewFileMissing(FileNotFoundError):
    """The requested review file does not exist as an ordinary file."""


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _rows(path: Path) -> Iterator[list[Any]]:
    if path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            yield from csv.reader(handle, strict=True)
        return
    if path.suffix.lower() != ".xlsx":
        raise ValueError("复核只接受 CSV 或 XLSX 文件")
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise ValueError("读取 XLSX 需要 openpyxl，也可以使用 CSV 复核队列") from exc
    with closing(load_workbook(path, read_only=True, data_only=False, keep_links=False)) as book:
        if "人工复核队列" not in book.sheetnames:
            raise ValueError("Excel 中缺少“人工复核队列”工作表")
        for row in book["人工复核队列"].iter_rows():
            if any(cell.data_type == "f" for cell in row):
                raise ValueError("复核工作表不能含有公式，请先粘贴为值")
            yield [cell.value for cell in row]


def _decisions(config: ProjectConfig, path: Path) -> Iterator[tuple[int, dict[str, str]]]:
    with closing(_rows(path)) as rows:
        headers = [_text(label) for label in next(rows, [])]
        required = [*wide_headers(config), *REVIEW_HEADERS]
        if len(set(headers)) != len(headers) or set(headers) != set(required):
            raise _ReviewInputRefused("复核表列名与当前项目或模板不一致，请从当前项目重新导出复核队列")
        for number, values in enumerate(rows, 2):
            if not any(value is not None and value != "" for value in values):
                continue
            # Excel omits trailing empty cells. Extra populated cells cannot
            # be assigned to a field, even if the decision column is empty.
            if len(values) > len(headers):
                raise _ReviewInputRefused(f"复核表第 {number} 行存在多余列")
            values += [None] * (len(headers) - len(values))
            yield number, dict(zip(headers, map(_text, values), strict=True))


def _corrections(config: ProjectConfig, row: dict[str, str], baseline: dict[str, str],
                 first: int, last: int) -> dict[str, dict[str, Any]]:
    changes: dict[str, dict[str, Any]] = {}
    editable = {"复核决定", "复核备注"}
    for spec in config.fields:
        label = spec.label
        edits: dict[str, Any] = {}
        for suffix, column in (("", "normalized_value"), ("_单位", "unit"), ("_页码", "page_no")):
            name = label + suffix
            editable.add(name)
            value = row[name]
            if value == "" or value == baseline[name]:
                continue  # a blank is not implicit permission to erase a field
            if value == CLEAR:
                edits[column] = None
            elif column == "page_no":
                if not re.fullmatch(r"[1-9][0-9]{0,6}", value) or not first <= int(value) <= last:
                    raise ValueError(f"{label} 的页码必须是所属页组内的正整数")
                edits[column] = int(value)
            else:
                edits[column] = value
        if edits:
            changes[spec.name] = edits
    for name, value in baseline.items():
        if name not in editable and value != row[name]:
            raise ValueError(f"只读列“{name}”已更改或 Excel 已截断内容，请核对原始 CSV")
    return changes


def _write_review_fields(conn, rid, edits):
    """Write normalized field changes vetted by the caller."""
    for name, changes in edits.items():
        conn.execute("INSERT OR IGNORE INTO field_values(record_id,field_name) VALUES(?,?)", (rid, name))
        # Only fixed column names from _corrections can appear in SET.
        updates = [f"{column}=?" for column in changes]
        if "normalized_value" in changes and changes["normalized_value"] is None:
            updates.append("raw_value=NULL")
        conn.execute(
            "UPDATE field_values SET " + ",".join(updates) +
            ",confidence=NULL,extraction_method='human_review',validation_status='human_reviewed' "
            "WHERE record_id=? AND field_name=?", (*changes.values(), rid, name),
        )


def _apply_row(config: ProjectConfig, db: Database, row: dict[str, str], rules: str,
               checked: set[str], decision: str) -> str:
    rid, digest, version = row["记录ID"], row["文档ID"], row["复核版本"]
    if (row["项目标识"] != db.project_id or row["规则摘要"] != rules
            or not rid or not digest or not re.fullmatch(r"[0-9a-f]{64}", version)):
        raise _ReviewInputRefused("项目、规则或复核版本不匹配")
    current = db.fetchone("""
        SELECT r.review_status,d.primary_path,d.page_count,x.digest,v.revision,
               COALESCE(g.first_page,1) AS first,COALESCE(g.last_page,d.page_count) AS last
        FROM active_records r JOIN active_documents d ON d.doc_id=r.doc_id
        JOIN extraction_dependencies x ON x.doc_id=d.doc_id
        JOIN record_revisions v ON v.record_id=r.record_id
        LEFT JOIN record_page_groups g ON g.record_id=r.record_id
        WHERE r.record_id=? AND d.sha256=?
    """, (rid, digest))
    if not current or current["digest"] != rules:
        raise _ReviewInputRefused("记录不属于当前批次或已换版，请重新导出")
    if digest not in checked:
        root = config.input_dir.resolve()
        cache = config.work_dir / "originals"
        primary_present = False
        for binding in db.iter_rows("SELECT DISTINCT source_path FROM active_sources WHERE doc_id=?", (digest,)):
            primary_present |= binding["source_path"] == current["primary_path"]
            source = _checked_path(Path(binding["source_path"]), root, cache)
            if sha256_file(source) != digest:
                raise ValueError("原件已移走或换版，请重新处理后复核")
        if not primary_present:
            raise ValueError("当前来源绑定不完整，请重新处理后复核")
        checked.add(digest)
    action = "human_accepted" if decision in ACCEPT else "human_rejected"
    fingerprint = hashlib.sha256(stable_json({**row, "复核决定": action}).encode()).hexdigest()
    saved = db.fetchone(
        "SELECT decision_hash,input_revision FROM review_receipts WHERE record_id=? AND base_revision=?",
        (rid, version),
    )
    if saved:
        if (saved["decision_hash"] == fingerprint and current["review_status"] == action
                and saved["input_revision"] == current["revision"]):
            return "unchanged"
        raise _ReviewInputRefused("该版本已裁决，不能用旧复核表覆盖")
    sql, params = _wide_query(config, review_only=True, record_id=rid)
    found = db.fetchone(sql, tuple(params))
    if found is None:
        raise _ReviewInputRefused("记录已经裁决或过期")
    columns = [*wide_headers(config), *REVIEW_HEADERS]
    original = review_values(db.project_id, tuple(found))
    baseline = dict(zip(columns, (_text(safe_cell(v, max_length=max(len(_text(v)), 32700))) for v in original), strict=True))
    if version != baseline["复核版本"]:
        raise _ReviewInputRefused("记录在导出后已变更，请重新导出复核队列")
    edits = _corrections(config, row, baseline, current["first"], current["last"])
    if action == "human_rejected" and edits:
        raise ValueError("排除记录时不能同时修改字段")
    before = [dict(r) for r in db.fetchall("SELECT * FROM field_values WHERE record_id=? ORDER BY field_name", (rid,))]
    conn = db.connection
    _write_review_fields(conn, rid, edits)
    now = utcnow()
    observations = [
        source["id"] for source in db.iter_rows(
            "SELECT id FROM active_sources WHERE doc_id=? ORDER BY id", (digest,),
        )
    ]
    conn.execute("""
        INSERT INTO review_receipts(record_id,base_revision,doc_id,rules_digest,decision_hash,
            decision,before_json,changes_json,decided_at,input_revision) VALUES(?,?,?,?,?,?,?,?,?,?)
    """, (rid, version, digest, rules, fingerprint, action,
          stable_json({"row": original, "fields": before, "source_observation_ids": observations}),
          stable_json({"fields": edits, "note": row["复核备注"]}), now, current["revision"]))
    conn.execute("""
        UPDATE records SET review_status=?,validation_status='human_reviewed',
            validation_messages=?,updated_at=? WHERE record_id=?
    """, (action, row["复核备注"], now, rid))
    return "accepted" if decision in ACCEPT else "rejected"


def apply_review(config: ProjectConfig, db: Database, file_path: str | Path) -> dict[str, int]:
    """Apply an entire review atomically. The same receipt is safe to replay."""
    if Path(db.path).resolve() != config.database.resolve():
        raise ValueError("复核数据库与当前项目不符")
    path = Path(file_path).expanduser().resolve()
    if not path.is_file():
        raise _ReviewFileMissing(f"复核文件不存在: {path}")
    rules = extraction_digest(config, EntityResolver.from_config(config))
    summary = {"rows": 0, "accepted": 0, "rejected": 0, "unchanged": 0, "skipped": 0, "missing": 0}
    checked: set[str] = set()
    with db.transaction(), closing(_decisions(config, path)) as decisions:
        for number, row in decisions:
            summary["rows"] += 1
            decision = row["复核决定"].strip().casefold()
            if not decision:
                summary["skipped"] += 1
                continue
            if decision not in ACCEPT | REJECT:
                raise ValueError(f"第 {number} 行复核决定无效，请填写确认或排除")
            try:
                key = _apply_row(config, db, row, rules, checked, decision)
            except _ReviewInputRefused as exc:
                raise _ReviewInputRefused(f"第 {number} 行复核失败，整批未写入。{exc}") from exc
            except (OSError, ValueError) as exc:
                raise ValueError(f"第 {number} 行复核失败，整批未写入。{exc}") from exc
            summary[key] += 1
        if not summary["accepted"] + summary["rejected"] + summary["unchanged"]:
            raise ValueError("未填写复核决定，未写入任何记录")
    return summary
