"""PDF record scope: explicit user-reviewed ranges bound to the exact source bytes."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .config import ProjectConfig

GROUP_HEADERS = ("页组序号", "页组起始页", "页组结束页")
_MAX_DOCUMENTS = 10000
_MAX_GROUPS = 10000


def page_plans(config: ProjectConfig) -> dict[str, list[list[int]]] | None:
    """Return None for legacy document scope; never infer a page boundary."""
    raw = config.extraction.get("record_grouping", {"mode": "document"})
    if not isinstance(raw, dict):
        raise ValueError("extraction.record_grouping 必须是带 mode 的对象")
    mode = raw.get("mode")
    if mode == "document" and set(raw) == {"mode"}:
        return None
    if mode != "page_groups" or set(raw) != {"mode", "documents"}:
        raise ValueError("record_grouping 仅接受 document 或 page_groups + documents")
    docs = raw["documents"]
    if not isinstance(docs, dict) or not 1 <= len(docs) <= _MAX_DOCUMENTS:
        raise ValueError(f"page_groups.documents 须包含 1 至 {_MAX_DOCUMENTS} 份 PDF 的 SHA-256")
    for key, ranges in docs.items():
        if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{64}", key):
            raise ValueError("页组必须按 PDF 原件的 64 位小写 SHA-256 指定，不接受文件名猜测")
        if not isinstance(ranges, list) or not 1 <= len(ranges) <= _MAX_GROUPS:
            raise ValueError(f"每份 PDF 须有 1 至 {_MAX_GROUPS} 个闭区间 [起始页, 结束页]")
        expected = 1
        for interval in ranges:
            if (not isinstance(interval, list) or len(interval) != 2 or
                    any(type(n) is not int for n in interval) or
                    interval[0] != expected or not interval[0] <= interval[1] <= 1_000_000):
                raise ValueError("页组必须自第 1 页连续、递增、无重叠，且使用正整数闭区间")
            expected = interval[1] + 1
    if str(config.llm.get("provider", "disabled")).lower() != "disabled":
        raise ValueError("page_groups 仅接受局部确定性字段规则；该模式不接受跨页组模型抽取")
    if any(f.label in GROUP_HEADERS for f in config.fields):
        raise ValueError("字段显示名不可与页组识别列同名")
    return docs


def checked_ranges(plans: dict[str, list[list[int]]], doc_id: str, page_count: int) -> list[list[int]]:
    ranges = plans.get(doc_id)
    if not ranges:
        raise ValueError(f"未给 PDF {doc_id} 指定页组（请核对文件内容 SHA-256）")
    if not page_count or ranges[-1][1] != page_count:
        raise ValueError(f"页组未完整覆盖 PDF 物理页：计划至 {ranges[-1][1]}，实际 {page_count}")
    return ranges


def require_complete_export(config: ProjectConfig, db: Any) -> None:
    """Protect previous exports: stale/reviewed/partial tables cannot masquerade as a new plan."""
    plans = page_plans(config)
    if plans is None:
        if db.fetchone("SELECT 1 FROM record_page_groups JOIN active_records USING(record_id) LIMIT 1"):
            raise ValueError("数据库中还有分组记录；请先按当前文档级配置重新抽取或复核，不能无分组标识导出")
        return
    from .dependencies import extraction_digest
    from .normalization import EntityResolver

    digest = extraction_digest(config, EntityResolver.from_config(config))
    docs = db.fetchall("SELECT d.doc_id, d.page_count, d.status, e.digest FROM active_documents d "
                       "LEFT JOIN extraction_dependencies e ON e.doc_id=d.doc_id", ())
    if set(plans) != {row["doc_id"] for row in docs}:
        raise ValueError("页组计划与已载入的 PDF 集合不一致；本次不覆盖旧导出")
    for doc in docs:
        want = checked_ranges(plans, doc["doc_id"], doc["page_count"])
        if doc["status"] != "extracted" or doc["digest"] != digest:
            raise ValueError("页组结果未完成或过期（含保留的人工复核记录）；本次不覆盖旧导出")
        got = db.fetchall("SELECT r.record_index,g.group_index,g.first_page,g.last_page FROM records r "
                          "LEFT JOIN record_page_groups g ON g.record_id=r.record_id "
                          "WHERE r.doc_id=? ORDER BY r.record_index", (doc["doc_id"],))
        if ([tuple(row) for row in got] != [(i,i,first,last) for i,(first,last) in enumerate(want, 1)]):
            raise ValueError("现有记录的页组与计划不一致；本次不覆盖旧导出")
