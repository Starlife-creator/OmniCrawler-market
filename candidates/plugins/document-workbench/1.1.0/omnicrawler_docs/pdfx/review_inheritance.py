"""Narrow, same-owner carry-forward; never reinterpret an old review sheet."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
from collections import Counter
from contextlib import closing
from pathlib import Path

from .exporter import REVIEW_HEADERS, _wide_query, review_values, wide_headers
from .record_groups import page_plans
from .review import _write_review_fields
from .utils import stable_json, utcnow

_HEX32 = re.compile(r"[0-9a-f]{32}\Z")
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_FIELDS = ("field_name", "raw_value", "normalized_value", "unit", "page_no",
           "evidence", "extraction_method", "confidence", "validation_status")
_ERR = "无法安全承接原有人工复核；已保留原确认代"


def _same(left, right):
    return stable_json(left) == stable_json(right)


def _sets(rows):
    groups = {}
    for source in rows:
        groups.setdefault(source["sha256"], Counter())[
            (source["file_path"], source["source_url"] or "")
        ] += 1
    return groups


def _current_rows(db, digest, directory, sources):
    rows = db.execute(
        "SELECT id,source_path,source_url FROM source_observations "
        "WHERE active=1 AND doc_id=? ORDER BY id", (digest,),
    ).fetchall()
    actual = Counter((row["source_path"], row["source_url"] or "") for row in rows)
    expected = Counter((str(directory / row["snapshot"]), row["source_url"] or "")
                       for row in sources if row["sha256"] == digest)
    if not expected or expected != actual:
        raise ValueError(_ERR)
    return [row["id"] for row in rows]


def _fields(db, rid):
    rows = db.execute(
        "SELECT " + ",".join(_FIELDS) + " FROM field_values "
        "WHERE record_id=? ORDER BY field_name", (rid,),
    ).fetchall()
    return [dict(row) for row in rows]


def _retained_fields(config, prior, fresh, changes, pages):
    if not isinstance(prior, list) or not all(isinstance(item, dict) for item in prior):
        raise ValueError(_ERR)
    if any(set(item) != {*_FIELDS, "id", "record_id"} for item in prior):
        raise ValueError(_ERR)
    if not isinstance(changes, dict) or set(changes) != {"fields", "note"}:
        # Repeated inherited provenance is not silently treated as new authority.
        raise ValueError(_ERR)
    edits, note = changes["fields"], changes["note"]
    if not isinstance(edits, dict) or not isinstance(note, str):
        raise ValueError(_ERR)
    if any(name not in config.field_map() for name in edits):
        raise ValueError(_ERR)
    baseline = [{key: row[key] for key in _FIELDS} for row in prior]
    if not _same(baseline, fresh):
        raise ValueError(_ERR)
    if any(name not in {row["field_name"] for row in baseline} for name in edits):
        raise ValueError(_ERR)
    retained = []
    for row in baseline:
        changed = edits.get(row["field_name"])
        if row["field_name"] in edits:
            if not isinstance(changed, dict) or not changed or set(changed) - {
                "normalized_value", "unit", "page_no",
            }:
                raise ValueError(_ERR)
            for key, value in changed.items():
                if value is not None and (
                    (key == "page_no" and (type(value) is not int or not 1 <= value <= pages))
                    or (key != "page_no" and not isinstance(value, str))
                ):
                    raise ValueError(_ERR)
            row = {**row, **changed, "confidence": None,
                   "extraction_method": "human_review", "validation_status": "human_reviewed"}
            if "normalized_value" in changed and changed["normalized_value"] is None:
                row["raw_value"] = None
        retained.append(row)
    return retained


def carry_direct_review(
    config, fresh, parent_path: Path, parent, stage: Path, current_sources, config_digest,
    *, original_config_path, poll=None,
):
    """Carry still-active direct parent decisions together before export.

    A new generation must keep every eligible direct decision or keep the old
    generation. An inherited receipt is not another manual decision.
    """
    previous = parent[0]
    before = _sets(previous["sources"])
    after = _sets(current_sources)
    selected = sorted(digest for digest in before if before[digest] == after.get(digest))
    if not selected:
        return
    if poll is not None:
        poll()

    expected = previous["files"][parent_path.name]
    # Use only the exact already-verified standalone snapshot bytes, checking
    # the opened handle before any read. Do not follow a replacement link.
    before_file = parent_path.lstat()
    if (not stat.S_ISREG(before_file.st_mode)
            or getattr(before_file, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or parent_path.resolve(strict=True) != parent_path
            or before_file.st_size != expected["size"]):
        raise ValueError(_ERR)
    with open(parent_path, "rb", opener=lambda path, flags: os.open(
        path, flags | getattr(os, "O_NOFOLLOW", 0),
    )) as handle:
        opened = os.fstat(handle.fileno())
        if (not os.path.samestat(before_file, opened) or not stat.S_ISREG(opened.st_mode)
                or opened.st_size != expected["size"] or opened.st_mtime_ns != before_file.st_mtime_ns):
            raise ValueError(_ERR)
        data = handle.read(expected["size"] + 1)
        after_file = os.fstat(handle.fileno())
        if after_file.st_size != opened.st_size or after_file.st_mtime_ns != opened.st_mtime_ns:
            raise ValueError(_ERR)
    if len(data) != expected["size"] or hashlib.sha256(data).hexdigest() != expected["sha256"]:
        raise ValueError(_ERR)
    with closing(sqlite3.connect(":memory:")) as old:
        old.deserialize(data)
        old.row_factory = sqlite3.Row
        old.execute("PRAGMA query_only=ON")
        old.execute("PRAGMA trusted_schema=OFF")
        if old.execute("SELECT project_id FROM project_identity WHERE singleton=1").fetchone()[0] != fresh.project_id:
            raise ValueError(_ERR)
        query = """
            SELECT r.record_id,r.doc_id,r.record_index,r.review_status,r.validation_status,
                   r.validation_messages,r.extraction_method,r.confidence,
                   d.page_count,v.revision,e.digest
              FROM records r JOIN documents d USING(doc_id)
              JOIN record_revisions v USING(record_id)
              JOIN extraction_dependencies e USING(doc_id)
             WHERE d.active=1 AND r.review_status IN ('human_accepted','human_rejected')
               AND r.doc_id IN ({})
        """.format(",".join("?" for _ in selected))
        # If a reviewed member's ownership row is missing, the matched source
        # may not silently lose its decision through the joins above.
        locks = old.execute(
            "SELECT COUNT(*) FROM records r JOIN documents d USING(doc_id) "
            "WHERE d.active=1 AND r.review_status IN ('human_accepted','human_rejected') "
            "AND r.doc_id IN (" + ",".join("?" for _ in selected) + ")",
            selected,
        ).fetchone()[0]
        if not locks:
            return
        if (page_plans(config) is not None or config.path != original_config_path
                or config_digest != previous["config_sha256"]):
            raise ValueError(_ERR)
        rows = old.execute(query + " ORDER BY r.record_id", selected)
        with fresh.transaction() as db:
            count = 0
            last_record = None
            for hit in rows:
                record_id = hit["record_id"]
                if (not isinstance(record_id, str) or not record_id
                        or record_id == last_record or count >= locks):
                    raise ValueError(_ERR)
                if poll is not None:
                    poll()
                _carry_record(
                    config, db, old, hit, parent=parent, stage=stage,
                    current_sources=current_sources, active_sources=after, project_id=fresh.project_id,
                )
                last_record = record_id
                count += 1
            # A missing dependency/revision join must not silently drop a decision.
            if count != locks:
                raise ValueError(_ERR)
            if poll is not None:
                poll()


def _carry_record(
    config, db, old, hit, *, parent, stage, current_sources, active_sources, project_id,
):
    previous, directory, pointer_bytes, _ = parent
    rid, digest, old_revision, rules = (hit[k] for k in ("record_id", "doc_id", "revision", "digest"))
    receipt = old.execute(
        "SELECT * FROM review_receipts WHERE record_id=? AND doc_id=? AND rules_digest=? "
        "AND decision=? AND input_revision=?", (rid, digest, rules, hit["review_status"], old_revision),
    ).fetchmany(2)
    if (len(receipt) != 1 or not _HEX32.fullmatch(old_revision)
            or not _HEX64.fullmatch(receipt[0]["base_revision"])
            or not _HEX64.fullmatch(receipt[0]["decision_hash"])):
        raise ValueError(_ERR)
    source_receipt = receipt[0]
    old_before = json.loads(source_receipt["before_json"])
    edits = json.loads(source_receipt["changes_json"])
    if (not isinstance(old_before, dict) or set(old_before) != {"row", "fields", "source_observation_ids"}
            or not _same(old_before["source_observation_ids"],
                         _current_rows(old, digest, directory, previous["sources"]))):
        raise ValueError(_ERR)
    keys = wide_headers(config) + REVIEW_HEADERS
    if not isinstance(old_before["row"], list) or len(old_before["row"]) != len(keys):
        raise ValueError(_ERR)
    original = dict(zip(keys, old_before["row"], strict=True))
    expected_token = hashlib.sha256(
        stable_json([*old_before["row"][:-3], old_revision]).encode()).hexdigest()
    if (expected_token != source_receipt["base_revision"]
            or old_before["row"][-3:] != [expected_token, "", ""]
            or original["记录ID"] != rid or original["文档ID"] != digest
            or original["项目标识"] != project_id or original["规则摘要"] != rules):
        raise ValueError(_ERR)
    old_fields = _fields(old, rid)
    old_parse = old.execute(
        "SELECT stage,digest FROM processing_dependencies WHERE doc_id=? ORDER BY stage", (digest,),
    ).fetchall()
    if not any(row[0] == "parse" for row in old_parse):
        raise ValueError(_ERR)
    if old.execute("SELECT 1 FROM record_page_groups WHERE record_id=?", (rid,)).fetchone():
        raise ValueError(_ERR)
    rec = db.execute(
        "SELECT r.record_index,r.review_status,r.extraction_method,r.confidence,"
        "d.page_count,d.sha256,v.revision,e.digest FROM records r JOIN documents d USING(doc_id) "
        "JOIN record_revisions v USING(record_id) JOIN extraction_dependencies e USING(doc_id) "
        "WHERE d.active=1 AND r.record_id=? AND r.doc_id=?", (rid, digest),
    ).fetchone()
    if (rec is None or rec["review_status"] != "needs_review"
            or rec["digest"] != rules or rec["sha256"] != digest or not _HEX32.fullmatch(rec["revision"])
            or rec["revision"] == old_revision
            or any(rec[k] != hit[k] for k in ("record_index", "page_count", "extraction_method", "confidence"))
            or [tuple(row) for row in old_parse] != [tuple(row) for row in db.execute(
                "SELECT stage,digest FROM processing_dependencies WHERE doc_id=? ORDER BY stage", (digest,))]
            or db.execute("SELECT 1 FROM record_page_groups WHERE record_id=?", (rid,)).fetchone()):
        raise ValueError(_ERR)
    ids = _current_rows(db, digest, stage, current_sources)
    if (not isinstance(old_before["fields"], list) or any(
            not isinstance(field, dict) or field.get("record_id") != rid for field in old_before["fields"])):
        raise ValueError(_ERR)
    original_fields = _fields(db, rid)
    wanted = _retained_fields(config, old_before["fields"], original_fields, edits, rec["page_count"])
    if (not _same(wanted, old_fields) or hit["validation_status"] != "human_reviewed"
            or edits["note"] != hit["validation_messages"]
            or (hit["review_status"] == "human_rejected" and edits["fields"])):
        raise ValueError(_ERR)
    sql, params = _wide_query(config, review_only=True, record_id=rid)
    row = db.execute(sql, tuple(params)).fetchone()
    if row is None:
        raise ValueError(_ERR)
    current_baseline = {
        "row": review_values(project_id, tuple(row)),
        "fields": original_fields, "source_observation_ids": ids,
    }
    inherited = {
        "kind": "workbench-review-inheritance-v1",
        "project_id": project_id, "doc_id": digest, "record_id": rid,
        "parent_generation": previous["generation"],
        "parent_manifest_sha256": json.loads(pointer_bytes)["manifest_sha256"],
        "parent_base_revision": source_receipt["base_revision"],
        "parent_decision_hash": source_receipt["decision_hash"],
        "parent_input_revision": old_revision,
        "input_revision": rec["revision"], "rules_digest": rules,
        "active_sources_sha256": hashlib.sha256(
            stable_json(sorted(active_sources[digest].items())).encode()).hexdigest(),
        "current_before_sha256": hashlib.sha256(stable_json(current_baseline).encode()).hexdigest(),
        "decision": hit["review_status"],
    }
    linked_hash = hashlib.sha256(stable_json(inherited).encode()).hexdigest()
    _write_review_fields(db, rid, edits["fields"])
    if not _same(_fields(db, rid), wanted):
        raise ValueError(_ERR)
    db.execute(
        "INSERT INTO review_receipts(record_id,base_revision,doc_id,rules_digest,decision_hash,"
        "decision,before_json,changes_json,decided_at,input_revision) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (rid, "inherit-v1:" + linked_hash, digest, rules, linked_hash, hit["review_status"],
         stable_json(current_baseline), stable_json({**edits, "inheritance": inherited}),
         source_receipt["decided_at"], rec["revision"]),
    )
    db.execute(
        "UPDATE records SET review_status=?,validation_status='human_reviewed',"
        "validation_messages=?,updated_at=? WHERE record_id=?",
        (hit["review_status"], edits["note"], utcnow(), rid),
    )
